#!/usr/bin/env python3
"""Run the Supertrend full-position strategy with Longbridge OpenAPI."""

from __future__ import annotations

import argparse
import json
import math
import os
import urllib.request
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Iterable, Sequence


@dataclass(frozen=True)
class Candle:
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class SupertrendBar:
    atr: Decimal | None
    up: Decimal | None
    dn: Decimal | None
    trend: int
    buy_signal: bool
    sell_signal: bool


@dataclass(frozen=True)
class StrategyDecision:
    symbol: str
    strategy: str
    action: str
    reason: str
    latest_close: Decimal
    trend: int | None
    buy_signal: bool
    sell_signal: bool
    final_clear_signal: bool
    position_quantity: Decimal
    order_type: str = "MO"
    limit_price: Decimal | None = None
    fractional_shares: bool = False
    use_margin: bool = False


def decimal_from(value: Any) -> Decimal:
    return Decimal(str(value))


def load_env_file(path: str) -> None:
    with open(path, "r", encoding="utf-8") as file:
        for line_number, raw_line in enumerate(file, 1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                raise ValueError(f"{path}:{line_number} 缺少 KEY=VALUE 格式")
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if not key:
                raise ValueError(f"{path}:{line_number} 环境变量名为空")
            os.environ.setdefault(key, value)


def register_oauth_client(
    client_name: str = "Supertrend Longbridge Bot",
    redirect_uri: str = "http://localhost:60355/callback",
) -> str:
    payload = {
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": client_name,
    }
    request = urllib.request.Request(
        "https://openapi.longbridge.com/oauth2/register",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    client_id = data.get("client_id")
    if not client_id:
        raise RuntimeError("OAuth client 注册响应中没有 client_id")
    return str(client_id)


def true_ranges(candles: Sequence[Candle]) -> list[Decimal]:
    ranges: list[Decimal] = []
    for index, candle in enumerate(candles):
        if index == 0:
            ranges.append(candle.high - candle.low)
            continue
        prev_close = candles[index - 1].close
        ranges.append(
            max(
                candle.high - candle.low,
                abs(candle.high - prev_close),
                abs(candle.low - prev_close),
            )
        )
    return ranges


def sma(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    output: list[Decimal | None] = []
    rolling = Decimal("0")
    for index, value in enumerate(values):
        rolling += value
        if index >= period:
            rolling -= values[index - period]
        output.append(rolling / Decimal(period) if index >= period - 1 else None)
    return output


def rma(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    output: list[Decimal | None] = []
    previous: Decimal | None = None
    for index, value in enumerate(values):
        if index < period - 1:
            output.append(None)
            continue
        if previous is None:
            previous = sum(values[:period], Decimal("0")) / Decimal(period)
        else:
            previous = (previous * Decimal(period - 1) + value) / Decimal(period)
        output.append(previous)
    return output


def supertrend(
    candles: Sequence[Candle],
    atr_period: int = 10,
    multiplier: Decimal = Decimal("3.0"),
    change_atr: bool = True,
) -> list[SupertrendBar]:
    if atr_period < 1:
        raise ValueError("atr_period must be >= 1")
    if not candles:
        return []

    trs = true_ranges(candles)
    atr_values = rma(trs, atr_period) if change_atr else sma(trs, atr_period)

    bars: list[SupertrendBar] = []
    prev_up: Decimal | None = None
    prev_dn: Decimal | None = None
    prev_trend = 1

    for index, candle in enumerate(candles):
        atr = atr_values[index]
        up: Decimal | None = None
        dn: Decimal | None = None
        trend = prev_trend

        if atr is not None:
            src = (candle.high + candle.low) / Decimal("2")
            raw_up = src - multiplier * atr
            raw_dn = src + multiplier * atr
            up1 = prev_up if prev_up is not None else raw_up
            dn1 = prev_dn if prev_dn is not None else raw_dn
            prev_close = candles[index - 1].close if index > 0 else candle.close

            up = max(raw_up, up1) if prev_close > up1 else raw_up
            dn = min(raw_dn, dn1) if prev_close < dn1 else raw_dn

            if prev_trend == -1 and candle.close > dn1:
                trend = 1
            elif prev_trend == 1 and candle.close < up1:
                trend = -1

        bars.append(
            SupertrendBar(
                atr=atr,
                up=up,
                dn=dn,
                trend=trend,
                buy_signal=trend == 1 and prev_trend == -1,
                sell_signal=trend == -1 and prev_trend == 1,
            )
        )
        prev_up = up
        prev_dn = dn
        prev_trend = trend

    return bars


def decide_trade(
    candles: Sequence[Candle],
    position_quantity: Decimal,
    symbol: str = "",
    atr_period: int = 10,
    multiplier: Decimal = Decimal("3.0"),
    change_atr: bool = True,
    close_on_last_bar: bool = False,
) -> StrategyDecision:
    bars = supertrend(candles, atr_period, multiplier, change_atr)
    if not bars:
        raise ValueError("at least one candle is required")

    latest = bars[-1]
    final_clear_signal = close_on_last_bar and position_quantity > 0
    if latest.buy_signal and not final_clear_signal and position_quantity == 0:
        action = "buy"
        reason = "Supertrend Buy"
    elif (latest.sell_signal or final_clear_signal) and position_quantity > 0:
        action = "sell"
        reason = "最新一天清仓" if final_clear_signal else "Supertrend Sell"
    else:
        action = "hold"
        reason = "No actionable signal"

    return StrategyDecision(
        symbol=symbol,
        strategy="supertrend",
        action=action,
        reason=reason,
        latest_close=candles[-1].close,
        trend=latest.trend,
        buy_signal=latest.buy_signal,
        sell_signal=latest.sell_signal,
        final_clear_signal=final_clear_signal,
        position_quantity=position_quantity,
    )


def moving_average(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    return sma(values, period)


def decide_ma_cross_trade(
    candles: Sequence[Candle],
    position_quantity: Decimal,
    symbol: str = "",
    fast_period: int = 20,
    slow_period: int = 50,
) -> StrategyDecision:
    if fast_period < 1 or slow_period < 1:
        raise ValueError("fast_period and slow_period must be >= 1")
    if fast_period >= slow_period:
        raise ValueError("fast_period must be < slow_period")
    if len(candles) < slow_period + 1:
        raise ValueError(f"at least {slow_period + 1} candles are required")

    closes = [candle.close for candle in candles]
    fast = moving_average(closes, fast_period)
    slow = moving_average(closes, slow_period)
    prev_fast = fast[-2]
    prev_slow = slow[-2]
    latest_fast = fast[-1]
    latest_slow = slow[-1]
    if None in (prev_fast, prev_slow, latest_fast, latest_slow):
        raise ValueError("not enough candles to calculate moving averages")

    buy_signal = prev_fast <= prev_slow and latest_fast > latest_slow
    sell_signal = prev_fast >= prev_slow and latest_fast < latest_slow
    if buy_signal and position_quantity == 0:
        action = "buy"
        reason = f"MA Cross Buy {fast_period}/{slow_period}"
    elif sell_signal and position_quantity > 0:
        action = "sell"
        reason = f"MA Cross Sell {fast_period}/{slow_period}"
    else:
        action = "hold"
        reason = "No actionable signal"

    return StrategyDecision(
        symbol=symbol,
        strategy="ma_cross",
        action=action,
        reason=reason,
        latest_close=candles[-1].close,
        trend=1 if latest_fast > latest_slow else -1,
        buy_signal=buy_signal,
        sell_signal=sell_signal,
        final_clear_signal=False,
        position_quantity=position_quantity,
    )


def decide_strategy_trade(
    strategy_config: dict[str, Any],
    candles: Sequence[Candle],
    position_quantity: Decimal,
    symbol: str,
) -> StrategyDecision:
    strategy_name = strategy_config.get("name", "supertrend")
    if strategy_name == "supertrend":
        return decide_trade(
            candles,
            position_quantity=position_quantity,
            symbol=symbol,
            atr_period=int(strategy_config.get("atr_period", 10)),
            multiplier=decimal_from(strategy_config.get("multiplier", "3.0")),
            change_atr=bool(strategy_config.get("change_atr", True)),
            close_on_last_bar=bool(strategy_config.get("close_on_last_bar", False)),
        )
    if strategy_name == "ma_cross":
        return decide_ma_cross_trade(
            candles,
            position_quantity=position_quantity,
            symbol=symbol,
            fast_period=int(strategy_config.get("fast_period", 20)),
            slow_period=int(strategy_config.get("slow_period", 50)),
        )
    raise ValueError(f"不支持的策略：{strategy_name}")


def quantity_floor(value: Decimal) -> Decimal:
    return value.to_integral_value(rounding=ROUND_FLOOR)


def first_attr(obj: Any, names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def create_longbridge_config(auth: str, oauth_client_id: str | None, oauth_callback_port: int | None) -> Any:
    from longbridge.openapi import Config, OAuthBuilder

    if auth == "auto":
        auth = "oauth" if oauth_client_id or os.environ.get("LONGBRIDGE_CLIENT_ID") else "apikey"

    if auth == "oauth":
        client_id = oauth_client_id or os.environ.get("LONGBRIDGE_CLIENT_ID")
        if not client_id:
            raise SystemExit("OAuth 认证需要 --oauth-client-id 或 env 文件里的 LONGBRIDGE_CLIENT_ID")
        builder = OAuthBuilder(client_id, oauth_callback_port) if oauth_callback_port else OAuthBuilder(client_id)
        oauth = builder.build(lambda url: print(f"请在浏览器打开授权链接：{url}"))
        return Config.from_oauth(oauth)

    return Config.from_apikey_env()


class LongbridgeBroker:
    def __init__(
        self,
        auth: str = "auto",
        oauth_client_id: str | None = None,
        oauth_callback_port: int | None = None,
    ) -> None:
        try:
            from longbridge.openapi import QuoteContext, TradeContext
        except ImportError as exc:
            raise SystemExit(
                "缺少 longbridge SDK，请先执行：python -m pip install -r requirements.txt"
            ) from exc

        config = create_longbridge_config(auth, oauth_client_id, oauth_callback_port)
        self.quote_ctx = QuoteContext(config)
        self.trade_ctx = TradeContext(config)

        from longbridge.openapi import AdjustType, OrderSide, OrderType, Period, TimeInForceType

        self.AdjustType = AdjustType
        self.OrderSide = OrderSide
        self.OrderType = OrderType
        self.Period = Period
        self.TimeInForceType = TimeInForceType

    def account_balance(self) -> Any:
        return self.trade_ctx.account_balance()

    def fetch_daily_candles(self, symbol: str, count: int) -> list[Candle]:
        raw = self.quote_ctx.candlesticks(
            symbol,
            self.Period.Day,
            count,
            self.AdjustType.NoAdjust,
        )
        candles = [
            Candle(
                open=decimal_from(first_attr(item, ["open"])),
                high=decimal_from(first_attr(item, ["high"])),
                low=decimal_from(first_attr(item, ["low"])),
                close=decimal_from(first_attr(item, ["close"])),
            )
            for item in raw
        ]
        if len(candles) < count:
            print(f"警告：只获取到 {len(candles)} 根日 K，少于请求的 {count} 根。")
        return candles

    def position_quantity(self, symbol: str) -> Decimal:
        response = self.trade_ctx.stock_positions([symbol])
        total = Decimal("0")
        for channel in first_attr(response, ["channels"], []):
            for position in first_attr(channel, ["positions"], []):
                if first_attr(position, ["symbol"]) == symbol:
                    total += decimal_from(first_attr(position, ["available_quantity", "quantity"], "0"))
        return total

    def estimate_buy_quantity(
        self,
        symbol: str,
        order_type_name: str,
        price: Decimal | None,
        fractional_shares: bool,
        use_margin: bool,
    ) -> Decimal:
        order_type = getattr(self.OrderType, order_type_name)
        response = self.trade_ctx.estimate_max_purchase_quantity(
            symbol=symbol,
            order_type=order_type,
            side=self.OrderSide.Buy,
            price=price,
            fractional_shares=fractional_shares,
        )
        attr = "margin_max_qty" if use_margin else "cash_max_qty"
        quantity = decimal_from(first_attr(response, [attr], "0"))
        return quantity if fractional_shares else quantity_floor(quantity)

    def submit_order(
        self,
        symbol: str,
        side_name: str,
        order_type_name: str,
        quantity: Decimal,
        price: Decimal | None,
        remark: str,
    ) -> Any:
        kwargs = {
            "symbol": symbol,
            "order_type": getattr(self.OrderType, order_type_name),
            "side": getattr(self.OrderSide, side_name),
            "submitted_quantity": quantity,
            "time_in_force": self.TimeInForceType.Day,
            "remark": remark,
        }
        if price is not None:
            kwargs["submitted_price"] = price
        return self.trade_ctx.submit_order(**kwargs)


def load_candles_from_json(path: str) -> list[Candle]:
    with open(path, "r", encoding="utf-8") as file:
        rows = json.load(file)
    return [
        Candle(
            open=decimal_from(row["open"]),
            high=decimal_from(row["high"]),
            low=decimal_from(row["low"]),
            close=decimal_from(row["close"]),
        )
        for row in rows
    ]


def load_watchlist(path: str) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)
    targets = data.get("targets") if isinstance(data, dict) else data
    if not isinstance(targets, list) or not targets:
        raise ValueError("watchlist 必须是非空 targets 列表")
    for index, target in enumerate(targets, 1):
        if not isinstance(target, dict):
            raise ValueError(f"watchlist 第 {index} 项必须是对象")
        if not target.get("symbol"):
            raise ValueError(f"watchlist 第 {index} 项缺少 symbol")
    return targets


def decision_with_order_options(decision: StrategyDecision, target: dict[str, Any]) -> StrategyDecision:
    return StrategyDecision(
        symbol=decision.symbol,
        strategy=decision.strategy,
        action=decision.action,
        reason=decision.reason,
        latest_close=decision.latest_close,
        trend=decision.trend,
        buy_signal=decision.buy_signal,
        sell_signal=decision.sell_signal,
        final_clear_signal=decision.final_clear_signal,
        position_quantity=decision.position_quantity,
        order_type=target.get("order_type", "MO"),
        limit_price=decimal_from(target["limit_price"]) if target.get("limit_price") is not None else None,
        fractional_shares=bool(target.get("fractional_shares", False)),
        use_margin=bool(target.get("use_margin", False)),
    )


def run_target(
    broker: LongbridgeBroker,
    target: dict[str, Any],
    default_bars: int,
    live: bool,
) -> StrategyDecision:
    symbol = str(target["symbol"])
    strategy_config = target.get("strategy", {"name": "supertrend"})
    if not isinstance(strategy_config, dict):
        raise ValueError(f"{symbol} 的 strategy 必须是对象")

    bars = int(target.get("bars", default_bars))
    candles = broker.fetch_daily_candles(symbol, bars)
    position_qty = broker.position_quantity(symbol)
    decision = decision_with_order_options(
        decide_strategy_trade(strategy_config, candles, position_qty, symbol),
        target,
    )

    print(json.dumps(asdict(decision), ensure_ascii=False, default=str, indent=2))
    if decision.action == "hold":
        return decision

    order_price = decision.limit_price
    if decision.order_type in {"LO", "ELO"} and order_price is None:
        order_price = decision.latest_close

    if decision.action == "buy":
        quantity = broker.estimate_buy_quantity(
            symbol,
            decision.order_type,
            order_price,
            decision.fractional_shares,
            decision.use_margin,
        )
    else:
        quantity = decision.position_quantity

    if quantity <= 0 or (not decision.fractional_shares and math.floor(float(quantity)) <= 0):
        print(f"{symbol}: 可交易数量为 0，跳过下单。quantity={quantity}")
        return decision

    if not live:
        print(
            "DRY-RUN：未真实下单。加 --live 才会提交："
            f"{decision.action} {symbol} qty={quantity} type={decision.order_type} price={order_price}"
        )
        return decision

    response = broker.submit_order(
        symbol,
        "Buy" if decision.action == "buy" else "Sell",
        decision.order_type,
        quantity,
        order_price,
        decision.reason,
    )
    print(response)
    return decision


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Longbridge Supertrend full-position bot")
    parser.add_argument("--symbol", help="长桥证券代码，例如 AAPL.US 或 700.HK")
    parser.add_argument("--watchlist", help="多股票监控配置 JSON；提供后会忽略 --symbol 策略参数")
    parser.add_argument("--env-file", default=".env", help="读取长桥 API 环境变量的文件，默认 .env")
    parser.add_argument("--auth", choices=["auto", "oauth", "apikey"], default="auto", help="认证方式，默认 auto")
    parser.add_argument("--oauth-client-id", help="OAuth client_id；也可放在 env 文件的 LONGBRIDGE_CLIENT_ID")
    parser.add_argument("--oauth-callback-port", type=int, help="OAuth 回调端口，默认使用 SDK 默认值")
    parser.add_argument("--register-oauth-client", action="store_true", help="注册 OAuth client 并打印 client_id，不连接账户")
    parser.add_argument("--oauth-client-name", default="Supertrend Longbridge Bot", help="注册 OAuth client 时使用的名称")
    parser.add_argument("--oauth-redirect-uri", default="http://localhost:60355/callback", help="注册 OAuth client 时使用的回调地址")
    parser.add_argument("--check-account", action="store_true", help="只读取账户资产验证连接，不交易")
    parser.add_argument("--bars", type=int, default=200, help="拉取最近多少根日 K")
    parser.add_argument("--atr-period", type=int, default=10)
    parser.add_argument("--multiplier", type=Decimal, default=Decimal("3.0"))
    parser.add_argument("--use-sma-atr", action="store_true", help="对应 Pine 的 changeAtr=false")
    parser.add_argument("--close-on-last-bar", action="store_true", help="复刻 Pine 回测里的最新一天清仓；实盘慎用")
    parser.add_argument("--order-type", choices=["MO", "LO", "ELO"], default="MO")
    parser.add_argument("--limit-price", type=Decimal, default=None, help="LO/ELO 下单价格；不传则用最新收盘价估算和下单")
    parser.add_argument("--fractional-shares", action="store_true", help="允许估算小数股")
    parser.add_argument("--use-margin", action="store_true", help="用 margin_max_qty 估算全仓数量，默认只用 cash_max_qty")
    parser.add_argument("--live", action="store_true", help="真实提交订单；默认只打印 dry-run")
    parser.add_argument("--candles-json", help="从本地 JSON 读取 K 线，用于离线验证")
    parser.add_argument("--position-qty", type=Decimal, help="离线验证时手动指定持仓数量")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.env_file and os.path.exists(args.env_file):
        load_env_file(args.env_file)

    broker: LongbridgeBroker | None = None

    if args.register_oauth_client:
        client_id = register_oauth_client(args.oauth_client_name, args.oauth_redirect_uri)
        print("OAuth client 注册成功。把下面这一行写入 .env：")
        print(f"LONGBRIDGE_CLIENT_ID={client_id}")
        return 0

    if args.check_account:
        broker = LongbridgeBroker(args.auth, args.oauth_client_id, args.oauth_callback_port)
        balances = broker.account_balance()
        print("连接成功，已读取账户资产。为避免泄露敏感信息，只显示账户条目数量。")
        print(json.dumps({"account_balance_items": len(balances)}, ensure_ascii=False, indent=2))
        return 0

    if args.watchlist:
        broker = LongbridgeBroker(args.auth, args.oauth_client_id, args.oauth_callback_port)
        decisions = []
        for target in load_watchlist(args.watchlist):
            print(f"===== {target['symbol']} =====")
            decisions.append(run_target(broker, target, args.bars, args.live))
        summary = {
            "total": len(decisions),
            "buy": sum(1 for item in decisions if item.action == "buy"),
            "sell": sum(1 for item in decisions if item.action == "sell"),
            "hold": sum(1 for item in decisions if item.action == "hold"),
        }
        print(json.dumps({"summary": summary}, ensure_ascii=False, indent=2))
        return 0

    if not args.symbol:
        raise SystemExit("请提供 --symbol，例如：--symbol AAPL.US")

    if args.candles_json:
        candles = load_candles_from_json(args.candles_json)
        position_qty = args.position_qty or Decimal("0")
    else:
        broker = LongbridgeBroker(args.auth, args.oauth_client_id, args.oauth_callback_port)
        candles = broker.fetch_daily_candles(args.symbol, args.bars)
        position_qty = broker.position_quantity(args.symbol)

    if len(candles) < args.atr_period + 2:
        raise SystemExit(f"K 线数量不足：至少需要 {args.atr_period + 2} 根，当前 {len(candles)} 根。")

    decision = decide_trade(
        candles,
        position_quantity=position_qty,
        symbol=args.symbol,
        atr_period=args.atr_period,
        multiplier=args.multiplier,
        change_atr=not args.use_sma_atr,
        close_on_last_bar=args.close_on_last_bar,
    )

    order_price = args.limit_price
    if args.order_type in {"LO", "ELO"} and order_price is None:
        order_price = decision.latest_close

    print(json.dumps(asdict(decision), ensure_ascii=False, default=str, indent=2))

    if decision.action == "hold":
        return 0

    if broker is None:
        print("离线模式：不会提交订单。")
        return 0

    if decision.action == "buy":
        quantity = broker.estimate_buy_quantity(
            args.symbol,
            args.order_type,
            order_price,
            args.fractional_shares,
            args.use_margin,
        )
    else:
        quantity = decision.position_quantity

    if quantity <= 0 or (not args.fractional_shares and math.floor(float(quantity)) <= 0):
        raise SystemExit(f"可交易数量为 0，跳过下单。quantity={quantity}")

    if not args.live:
        print(
            "DRY-RUN：未真实下单。加 --live 才会提交："
            f"{decision.action} {args.symbol} qty={quantity} type={args.order_type} price={order_price}"
        )
        return 0

    response = broker.submit_order(
        args.symbol,
        "Buy" if decision.action == "buy" else "Sell",
        args.order_type,
        quantity,
        order_price,
        decision.reason,
    )
    print(response)
    return 0


if __name__ == "__main__":
    if any(key in os.environ for key in ("LONGBRIDGE_APP_KEY", "LONGBRIDGE_ACCESS_TOKEN")):
        pass
    raise SystemExit(main())
