"""News controllers, registered independently of portfolio controllers."""
import os
from datetime import datetime
from flask import Blueprint, request, jsonify
from app_paths import DATA_DIR
from infrastructure.storage import load_json
from infrastructure.cache import TTLCache
from tools import quote as _quote
from services.news import (_watchlist_keywords, _is_finance_news, _relative_time, _push_strong_news, _classify_news, _norm_img, _fetch_sina_news, _fetch_eastmoney_news, _dedup_news, _analyze_news_sentiment, _news_pool, _MATCH_NOISE_PHRASES, _HOT_KEYWORDS)

news_api = Blueprint('news', __name__)

@news_api.route("/api/daily-news", methods=["GET"])
def api_daily_news():
    """每日财经新闻：多源聚合 + 持仓联动 + 摘要/分类 + AI 利好利空判断"""
    try:
        count = int(request.args.get("count", 40))
        count = max(1, min(count, 80))
        with_ai = request.args.get("ai", "0") == "1"

        import time as _time
        recent_hours = int(request.args.get("hours", 48))
        cutoff = int(_time.time()) - recent_hours * 3600

        news_list = _news_pool(finance_only=True)

        # 4) 时效过滤：保留最近 N 小时（无时间的保留）
        news_list = [n for n in news_list if (not n["ts"]) or n["ts"] >= cutoff]

        # 5) 分类 + 持仓精准联动 + 重磅标记 + 时间
        keywords = _watchlist_keywords()
        for n in news_list:
            title_clean = n["title"]
            full_clean = n["title"] + n["summary"]
            for p in _MATCH_NOISE_PHRASES:
                title_clean = title_clean.replace(p, "")
                full_clean = full_clean.replace(p, "")
            matched = set()
            for kw, name in keywords.items():
                # 2字以内的中文泛词只在标题里匹配，避免摘要中零散词误命中
                is_short = len(kw) <= 2 and all("\u4e00" <= c <= "\u9fff" for c in kw)
                hay = title_clean if is_short else full_clean
                if kw in hay:
                    matched.add(name)
            matched = sorted(matched)
            n["matched"] = matched
            n["related"] = bool(matched)
            n["category"] = _classify_news(n["title"], n["summary"])
            n["hot"] = any(k in full_clean for k in _HOT_KEYWORDS)
            n["sentiment"] = None
            n["reason"] = ""
            n["time"] = datetime.fromtimestamp(n["ts"]).strftime("%m-%d %H:%M") if n["ts"] else ""
            n["ago"] = _relative_time(n["ts"])

        # 6) 排序：相关 > 重磅 > 时间
        news_list.sort(key=lambda x: (x["related"], x["hot"], x["ts"]), reverse=True)
        if with_ai:
            # 先从完整新闻池保留全市场重磅配额，再截取展示列表。
            hot_quota = min(6, count // 2)
            hot = [n for n in news_list if n["hot"] and not n["related"]][:hot_quota]
            hot_titles = {n["title"] for n in hot}
            others = [n for n in news_list if n["title"] not in hot_titles]
            news_list = others[:count - len(hot)] + hot
            related = [n for n in news_list if n["related"]][:8]
            _analyze_news_sentiment(related + hot)
            news_list.sort(key=lambda x: (x["related"], x["hot"], x["ts"]), reverse=True)
        else:
            visible = news_list[:count]
            if count > 1 and all(n["related"] for n in visible):
                # 相关报道占满列表时，保留少量市场新闻供浏览。
                market = [n for n in news_list[count:] if not n["related"]][:min(6, count // 2)]
                if market:
                    visible = visible[:-len(market)] + market
            news_list = visible

        # 8) 持仓情绪概览：只统计“与持仓/自选相关”的已判级新闻，才代表“对你的影响”
        counts = {"非常利好": 0, "利好": 0, "中性": 0, "利空": 0, "非常利空": 0}
        for n in news_list:
            if n["related"] and n["sentiment"] in counts:
                counts[n["sentiment"]] += 1
        graded = sum(counts.values())
        bull = counts["非常利好"] * 2 + counts["利好"]
        bear = counts["非常利空"] * 2 + counts["利空"]
        if graded == 0:
            mood = "未判级" if any(n["related"] for n in news_list) else "无相关"
        else:
            mood = "偏多" if bull > bear else ("偏空" if bear > bull else "中性")

        # 9) 重磅消息推送到手机：仅推“与持仓/自选相关”的重磅，避免全市场噪音打扰
        #    全市场重磅仍保留在页面“市场大事”栏，但不推送到手机
        if with_ai and request.args.get("push", "0") == "1":
            strong = [n for n in news_list
                      if n["related"] and n["sentiment"] in ("非常利好", "非常利空")]
            _push_strong_news(strong)

        return jsonify({
            "news": news_list,
            "related_count": sum(1 for n in news_list if n["related"]),
            "sentiment_summary": counts,
            "mood": mood,
            "updated": datetime.now().strftime("%H:%M:%S"),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@news_api.route("/api/bank-sector", methods=["GET"])
def api_bank_sector():
    """板块行情与相关新闻；共享行情/新闻池，AI 分析仅在显式 ai=1 时启用。"""
    try:
        with_ai = request.args.get("ai", "0") == "1"
        portfolio = load_json(DATA_DIR / "portfolio.json", [])
        watchlist = load_json(DATA_DIR / "watchlist.json", [])
        all_items = portfolio + watchlist

        from sector_config import detect_sector, get_sector_config

        sectors_seen = set()
        sectors_config = []
        sector_names = {}
        resolved_items = []
        for item in all_items:
            sector_name = item.get("sector") or detect_sector(item["code"], item.get("name", ""))
            resolved_items.append((item, sector_name))
            name = (item.get("name") or "").strip()
            if (sector_name and name and "ETF" not in name and "指数" not in name and
                    "基金" not in name and len(name) >= 2):
                sector_names.setdefault(sector_name, set()).add(name)

        for item, sector_name in resolved_items:
            if not sector_name or sector_name in sectors_seen:
                continue
            sectors_seen.add(sector_name)
            if item.get("sector_stocks") and item.get("sector_keywords"):
                config = {
                    "name": sector_name,
                    "stocks": item["sector_stocks"],
                    "keywords": list(item["sector_keywords"]),
                }
            else:
                config = get_sector_config(sector_name)
                config["keywords"] = list(config.get("keywords", []))
            for name in sector_names.get(sector_name, set()):
                if name not in config["keywords"]:
                    config["keywords"].append(name)
            sectors_config.append(config)

        if not sectors_config:
            return jsonify({"sector": {"change_pct": 0}, "key_stocks": [], "news": [],
                            "analysis": "", "all_sectors": []})

        all_codes = sorted({code for sector in sectors_config for code in sector.get("stocks", [])})

        # 行情和新闻来源互不依赖，并行获取；新闻池只抓一次供所有板块过滤。
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as executor:
            quotes_future = executor.submit(_quote.get_quotes, all_codes)
            news_future = executor.submit(_news_pool)
            quotes = quotes_future.result()
            news_pool = news_future.result()

        all_sectors_data = []
        for sector in sectors_config:
            sector_data = {
                "name": sector["name"], "sector": {"change_pct": 0},
                "key_stocks": [], "news": [], "analysis": "",
            }

            key_stocks = []
            total_change = 0.0
            for code in sector.get("stocks", []):
                fields = quotes.get(_quote.code_prefix(code))
                if not fields or len(fields) <= _quote.F_CHANGE_PCT:
                    continue
                try:
                    change = float(fields[_quote.F_CHANGE_PCT] or 0)
                    key_stocks.append({
                        "name": fields[_quote.F_NAME],
                        "code": fields[_quote.F_CODE],
                        "price": float(fields[_quote.F_PRICE] or 0),
                        "change_pct": change,
                    })
                    total_change += change
                except (TypeError, ValueError):
                    continue
            sector_data["sector"] = {
                "change_pct": total_change / len(key_stocks) if key_stocks else 0,
            }
            key_stocks.sort(key=lambda row: row["change_pct"], reverse=True)
            sector_data["key_stocks"] = key_stocks

            keywords = sector.get("keywords", [])
            matched = [
                item for item in news_pool
                if keywords and any(keyword in item["title"] + item.get("summary", "")
                                    for keyword in keywords)
            ]
            matched.sort(key=lambda row: row.get("ts", 0), reverse=True)
            news = []
            for item in matched[:5]:
                timestamp = item.get("ts", 0)
                time_text = datetime.fromtimestamp(timestamp).strftime("%m-%d %H:%M") if timestamp else ""
                entry = f"[{time_text}] {item['title']}" if time_text else item["title"]
                if entry not in news:
                    news.append(entry)
            sector_data["news"] = news

            if not news:
                sector_data["analysis"] = "暂无该板块相关新闻，无法判断消息面"
            elif not with_ai:
                change = sector_data["sector"]["change_pct"]
                state = "偏强" if change >= 1 else ("偏弱" if change <= -1 else "震荡")
                sector_data["analysis"] = (
                    f"板块当前{state}（{change:+.2f}%），已匹配{len(news)}条相关新闻；"
                    "未启用AI方向判断"
                )
            else:
                import hashlib
                news_hash = hashlib.md5("".join(news).encode()).hexdigest()[:8]
                cache_key = f"{sector['name']}_{news_hash}"
                if not hasattr(api_bank_sector, "_analysis_cache"):
                    api_bank_sector._analysis_cache = TTLCache(maxsize=128, ttl=1800)
                cached_analysis = api_bank_sector._analysis_cache.get(cache_key)
                if cached_analysis:
                    sector_data["analysis"] = cached_analysis
                else:
                    try:
                        from langchain_openai import ChatOpenAI
                        llm = ChatOpenAI(
                            model="deepseek-chat",
                            api_key=os.getenv("DEEPSEEK_API_KEY"),
                            base_url="https://api.deepseek.com",
                            temperature=0.1,
                        )
                        prompt = (
                            f"根据以下新闻，判断对{sector['name']}板块的影响。用1句话总结，"
                            '格式：“利好/利空/中性，因为xxx”\n\n新闻：\n' +
                            "\n".join(news) + "\n\n结论："
                        )
                        analysis = llm.invoke(prompt).content.strip()
                        sector_data["analysis"] = analysis
                        api_bank_sector._analysis_cache[cache_key] = analysis
                    except Exception as error:
                        if "Insufficient Balance" in str(error):
                            sector_data["analysis"] = "API余额不足"

            all_sectors_data.append(sector_data)

        if all_sectors_data:
            result = dict(all_sectors_data[0])
            result["all_sectors"] = all_sectors_data
        else:
            result = {
                "sector": {"change_pct": 0}, "key_stocks": [], "news": [],
                "analysis": "", "all_sectors": [],
            }
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


