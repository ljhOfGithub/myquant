# Supertrend Longbridge Bot 使用说明

这个脚本把 `supertrend_full_position_strategy.pine` 的核心信号移植到 Python，并用长桥 OpenAPI 获取日 K、读取持仓、估算全仓可买数量和提交订单。

默认是 dry-run：只输出策略决策，不会下单。只有显式加 `--live` 才会真实下单。

## 1. 安装依赖

在 `/Users/jackie/Documents/quant` 执行：

```bash
python3 -m pip install -r requirements.txt
```

## 2. 配置长桥 OAuth

推荐用 OAuth。先注册 client：

```bash
python3 supertrend_longbridge_bot.py --register-oauth-client
```

命令会输出类似：

```bash
LONGBRIDGE_CLIENT_ID=xxxxx
```

把它写入 `.env`：

```bash
cp .env.example .env
```

编辑 `.env`，只填这一项即可：

```bash
LONGBRIDGE_CLIENT_ID=你的_client_id
```

第一次运行账户测试：

```bash
python3 supertrend_longbridge_bot.py --auth oauth --check-account
```

脚本会打印授权链接。打开链接、登录长桥并授权后，SDK 会把 token 自动保存到：

```bash
~/.longbridge/openapi/tokens/<client_id>
```

之后可以直接运行：

```bash
python3 supertrend_longbridge_bot.py --check-account
```

## 3. 查看账户余额

当前脚本的 `--check-account` 为了避免泄露敏感信息，只显示账户资产条目数量，不打印余额明细：

```bash
python3 supertrend_longbridge_bot.py --check-account
```

所以我现在不能直接知道你的账户余额；需要你完成 OAuth 授权，并且脚本要再加一个安全的 `--show-balance` 选项，才会按你确认的格式打印余额。

建议先只做连接验证。如果连接成功，再决定是否显示：

```text
现金余额
可用购买力
币种
账户类型
```

不要把完整账户响应、token、账号 ID 贴到公开位置。

## 4. 监控一只股票

只看策略决策，不下单：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US
```

输出示例：

```json
{
  "action": "hold",
  "reason": "No actionable signal",
  "latest_close": "195.64",
  "trend": 1,
  "buy_signal": false,
  "sell_signal": false,
  "final_clear_signal": false,
  "position_quantity": "0"
}
```

字段含义：

- `action`: `buy`、`sell` 或 `hold`
- `reason`: 触发原因
- `latest_close`: 最新一根日 K 收盘价
- `trend`: `1` 表示上升趋势，`-1` 表示下降趋势
- `buy_signal`: Supertrend 买入信号
- `sell_signal`: Supertrend 卖出信号
- `position_quantity`: 当前持仓数量

## 5. 真实交易

真实下单必须加 `--live`：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US --live
```

买入逻辑：

- 当前无持仓
- 出现 `buy_signal`
- 用长桥接口估算可买数量
- 默认用现金可买数量，市价单买入

卖出逻辑：

- 当前有持仓
- 出现 `sell_signal`
- 卖出当前可用持仓数量

强烈建议先连续 dry-run 观察几天，再开启 `--live`。

## 6. 控制策略参数

Pine 默认参数：

```text
ATR Period = 10
ATR Multiplier = 3.0
Change ATR Calculation Method = true
```

对应命令：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US --atr-period 10 --multiplier 3.0
```

如果要使用 Pine 里的 `changeAtr=false`，也就是 SMA ATR：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US --use-sma-atr
```

订单类型：

```bash
# 默认市价单
python3 supertrend_longbridge_bot.py --symbol AAPL.US --order-type MO

# 限价单，不给价格时用最新收盘价
python3 supertrend_longbridge_bot.py --symbol AAPL.US --order-type LO

# 指定限价
python3 supertrend_longbridge_bot.py --symbol AAPL.US --order-type LO --limit-price 195.00
```

资金控制：

```bash
# 默认：只用 cash_max_qty 估算全仓数量
python3 supertrend_longbridge_bot.py --symbol AAPL.US

# 使用 margin_max_qty 估算，风险更高
python3 supertrend_longbridge_bot.py --symbol AAPL.US --use-margin
```

不要在实盘里随便开启：

```bash
--close-on-last-bar
```

它是为了复刻 TradingView 回测最后一根 K 线强制清仓。实盘运行时，“最新一根 K”永远存在，这个参数可能导致每次运行都清仓。

## 7. 监控多只股票

现在支持用 watchlist JSON 一次监控多只股票，并且每只股票可以指定自己的策略和参数。

复制示例配置：

```bash
cp watchlist.example.json watchlist.json
```

编辑 `watchlist.json`：

```json
{
  "targets": [
    {
      "symbol": "AAPL.US",
      "bars": 200,
      "strategy": {
        "name": "supertrend",
        "atr_period": 10,
        "multiplier": "3.0",
        "change_atr": true,
        "close_on_last_bar": false
      },
      "order_type": "MO",
      "fractional_shares": false,
      "use_margin": false
    },
    {
      "symbol": "MSFT.US",
      "bars": 120,
      "strategy": {
        "name": "ma_cross",
        "fast_period": 20,
        "slow_period": 50
      },
      "order_type": "LO",
      "fractional_shares": false,
      "use_margin": false
    }
  ]
}
```

多股票 dry-run：

```bash
python3 supertrend_longbridge_bot.py --watchlist watchlist.json
```

多股票真实交易：

```bash
python3 supertrend_longbridge_bot.py --watchlist watchlist.json --live
```

当前内置策略：

- `supertrend`: 对应你的 Pine Supertrend 策略
- `ma_cross`: 简单均线交叉策略，`fast_period` 上穿 `slow_period` 买入，下穿卖出

注意：

- 当前买入仍然按单票估算最大可买数量。
- 如果多只股票同一天都有买入信号，第一只可能用掉全部现金。
- 当前还没有组合层面的资金分配、最大持仓数、单票仓位上限、黑名单、冷却期。

更稳妥的实盘版本下一步应该加这些配置：

```json
{
  "max_positions": 1,
  "cash_per_trade_pct": 100,
  "allow_new_buy_when_position_exists": false
}
```

这样程序会先做组合级判断，再决定哪只股票可以买，而不是每只股票各自“全仓”。

## 8. 定时监控

当前脚本是单次运行，不会常驻。

日线策略通常可以在目标市场收盘后运行一次，例如：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US
```

如果要自动化，可以用 macOS `launchd` 或 cron 定时运行。建议先定时 dry-run，把输出写入日志，确认稳定后再考虑 `--live`。

dry-run 日志示例：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US >> logs/aapl.log 2>&1
```

如果要写日志，先创建单个明确目录：

```bash
mkdir logs
```

## 9. 当前安全边界

脚本已经做了这些安全限制：

- 默认不真实下单
- 真实下单必须加 `--live`
- `.env` 已加入 `.gitignore`
- `--check-account` 不打印余额明细
- OAuth token 由长桥 SDK 保存，不写入 `.env`

当前还没有做：

- 多股票组合资金分配
- 风控止损/止盈
- 每日最多交易次数
- 交易日历判断
- 盘前/盘后禁止下单
- 余额明细脱敏展示
- 持仓列表脱敏展示

## 10. 常用命令

连接账户：

```bash
python3 supertrend_longbridge_bot.py --check-account
```

单只股票 dry-run：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US
```

单只股票真实交易：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US --live
```

修改策略参数：

```bash
python3 supertrend_longbridge_bot.py --symbol AAPL.US --atr-period 14 --multiplier 2.5
```

多股票 watchlist dry-run：

```bash
python3 supertrend_longbridge_bot.py --watchlist watchlist.json
```
