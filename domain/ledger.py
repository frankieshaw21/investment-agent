"""Pure ledger validation and deterministic position reconstruction."""
import math
import re
import uuid
from datetime import datetime

def _positive_shares(value):
    from decimal import Decimal, InvalidOperation

    try:
        quantity = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("数量必须为正整数") from None
    if not quantity.is_finite() or quantity <= 0 or quantity != quantity.to_integral_value():
        raise ValueError("数量必须为正整数")
    if quantity.adjusted() > 15 or quantity > 9007199254740991:
        raise ValueError("数量超出可精确表示的范围")
    return int(quantity)


class LedgerConflictError(ValueError):
    """交易账本与派生持仓不一致，禁止静默覆盖人工数据。"""


def _trade_datetime(value, position):
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed, parsed.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    raise ValueError(f"第 {position} 条交易日期格式无效，应为 YYYY-MM-DD HH:MM")


def _portfolio_signature(items):
    """只比较账本派生字段；止盈止损等人工元数据不参与一致性判断。"""
    signature = []
    for item in items or []:
        try:
            signature.append((
                str(item.get("market") or "").lower(),
                str(item.get("code") or "").strip(),
                int(item.get("shares")),
                round(float(item.get("cost")), 4),
            ))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None
    return sorted(signature)


def _calculate_trade_state(trades, existing_portfolio=None):
    """按交易日期校验账本、重算卖出收益和当前持仓，不允许任何时点超卖。"""
    positions = {}
    normalized = []
    metadata = {item.get("code"): dict(item) for item in (existing_portfolio or [])}
    ordered = []

    for original_index, raw in enumerate(trades):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {original_index + 1} 条交易格式无效")
        parsed, normalized_date = _trade_datetime(raw.get("date"), original_index + 1)
        ordered.append((parsed, original_index, normalized_date, raw))
    ordered.sort(key=lambda entry: (entry[0], entry[1]))

    for index, (_, _original_index, normalized_date, raw) in enumerate(ordered):
        trade = dict(raw)
        code = str(trade.get("code") or "").strip()
        action = str(trade.get("action") or "").strip().lower()
        if not re.fullmatch(r"\d{6}", code):
            raise ValueError(f"第 {index + 1} 条交易代码必须是6位数字")
        if action not in ("buy", "sell"):
            raise ValueError(f"第 {index + 1} 条交易方向无效")
        try:
            price = float(trade.get("price"))
            shares = _positive_shares(trade.get("shares"))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"第 {index + 1} 条交易价格必须是数字，数量必须为正整数")
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"第 {index + 1} 条交易价格必须为有限正数，数量必须为正整数")
        trade_id = str(trade.get("id") or "").strip()
        if trade_id and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", trade_id):
            raise ValueError(f"第 {index + 1} 条交易 ID 无效")

        trade.update({
            "id": trade_id or uuid.uuid4().hex,
            "date": normalized_date,
            "code": code,
            "name": str(trade.get("name") or code).strip()[:80] or code,
            "action": action,
            "price": price,
            "shares": shares,
            "amount": round(price * shares, 2),
        })
        trade.pop("profit", None)
        trade.pop("profit_pct", None)
        position = positions.get(code)

        if action == "buy":
            if position:
                total_cost = position["cost"] * position["shares"] + price * shares
                position["shares"] += shares
                position["cost"] = round(total_cost / position["shares"], 4)
            else:
                old_meta = metadata.get(code, {})
                position = {
                    "code": code,
                    "name": trade["name"] or old_meta.get("name") or code,
                    "cost": price,
                    "shares": shares,
                    "stop_loss": old_meta.get("stop_loss", round(price * 0.9, 4)),
                    "take_profit": old_meta.get("take_profit", round(price * 1.3, 4)),
                    "first_buy_date": normalized_date[:10],
                }
                for key in ("market", "notes"):
                    if key in old_meta:
                        position[key] = old_meta[key]
                positions[code] = position
        else:
            if not position:
                raise ValueError(f"第 {index + 1} 条交易超卖：{code} 当前无持仓")
            if shares > position["shares"]:
                raise ValueError(
                    f"第 {index + 1} 条交易超卖：{code} 卖出 {shares}，可用 {position['shares']}"
                )
            cost = position["cost"]
            trade["profit"] = round((price - cost) * shares, 2)
            trade["profit_pct"] = round((price / cost - 1) * 100, 2) if cost else 0
            position["shares"] -= shares
            if position["shares"] == 0:
                del positions[code]
        normalized.append(trade)

    return normalized, list(positions.values())


