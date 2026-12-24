# 沪深 300 历史回放接口

Python 3.11+，运行只使用标准库。解压后在根目录执行以下 PowerShell 命令。

```powershell
python -B -m unittest discover -s tests -v
$env:PYTHONPATH = "$PWD/src"
python -c "from market_regime import MarketReplay; print(MarketReplay('data/market_v3.csv').get('2026-12-22'))"
```

集成时可用 `python -m pip install .` 安装模块，另行挂载 `data/market_v3.csv` 并配置绝对路径。每个进程启动时加载一次。更换数据后重新创建实例。

```python
from market_regime import MarketReplay

market = MarketReplay("data/market_v3.csv")
result = market.get("2026-12-22T18:00:00+08:00")
if result["status"] == "ok":
    probability = result["high_volatility_5d"]["probability"]
```

## 返回约定

- 必填 as_of，接受 ISO 日期或时间、Python date 或 datetime。日期代表当日收盘后，无时区时间按北京时间处理。18 点前仅使用前一日及更早记录。18 点为演示约定，未经供应商实际发布时间验证。
- 可用日为 2016-01-04 至 2026-12-22。区间内非交易日回退至最近记录。调用方须展示实际 `as_of`。缺失日期不会额外核对交易日历。
- `status=ok` 可作历史展示。有效查询日早于首条返回 `no_data` 且没有预测，晚于末条返回 `stale` 和最后快照，调用方应停止当期解读。非法日期抛 ValueError。固定 `mode=historical_replay`、`validation_status=diagnostic_only`。
- `trend` 和 `risk_20d` 表示当前趋势与波动档位。对应的 `trend_days`、`risk_days` 为连续交易日数。`return20`、`volatility_20d_ann` 和分档边界均为小数。
- `hmm.low_mid_high` 为当日低、中、高振幅状态的过滤概率，最大概率低于 0.6 时 `uncertain=true`。
- `high_volatility_5d.probability` 估计未来 5 个交易日年化波动超过当期 `threshold_ann` 的概率。`historical_rate` 是该月训练样本中的事件频率。波动包含上涨与下跌。禁止展示为跌幅、下跌概率或个股结论。

例如查询 2026-12-22 收盘后，趋势为震荡，持续 18 个交易日，20 日波动档为中。未来 5 日年化波动超过 19.97% 的估计概率约 9.59%，历史基准为 19.46%。这条预测在该快照内尚未结算。

交付包只提供历史查询。生产更新需要另建行情入库、交易日完整性校验、定时计算、时点可用性审计和前瞻校准监控。
