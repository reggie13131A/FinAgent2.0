# Market Engine V3 · 沪深 300 收盘后批处理

本包用于内部联调，含 Replay 查询模块与本地测试行情。在独立 Python 3.11 环境解压后，从包根目录运行以下命令。已有 Replay 的服务进程只需继续加载 CSV，建议批处理用独立环境。

```powershell
python -m pip install ".[sina]"
python -B check.py
python -m market_engine --sina --output data/market_engine_v3.csv
```

本地行情模式只需安装 `python -m pip install .`。以下命令使用固定测试数据。

```powershell
python -m market_engine --prices fixtures/prices.csv --calendar fixtures/calendar.csv --day 2026-12-22 --output data/demo.csv --pe fixtures/pe.csv --sh000905 fixtures/sh000905.csv --sh000016 fixtures/sh000016.csv --yields fixtures/yields.csv
```

行情 CSV 必须从 2005-01-04 起覆盖沪深 300 全部交易日，含 date、high、low、close。交易日历列为 trade_date。日期升序且唯一，使用 YYYY-MM-DD。可通过 Python 调用 `market_engine.update(prices, calendar, day, output, pe=..., sh000905=..., sh000016=..., yields=...)`，参数均传字符串。仓库内开发时将 engine 和 src 同时加入 PYTHONPATH。压缩包已包含两个模块。

10 日方向模型需要额外输入：`--pe`（沪深 300 月度 PE，列 date、pe_ttm）、`--sh000905` 与 `--sh000016`（中证 500 / 上证 50 日线，含 close）、`--yields`（国债收益率日线，含 cn10y，内部按 ffill(5).shift(2) 时点对齐）。四个参数必须同时提供；缺省时快照仍生成，但方向两列为空、查询接口返回 null。

## 接入

将联网命令交给后端调度器在北京时间每日 18 点后单实例执行，设置超时、失败告警和重试。未配置系统定时任务。联网默认取新浪交易日历中截至北京时间 18 点已结束的最近交易日。18 点是运行约定，不能保证数据源已发布。日历过期、报价缺失、无效价格或日期倒退会报错退出。行情来源可能修订历史，建议按天留存输入和输出并核对历史差异。

每次从头计算因子，按年重新拟合 HMM，按月用已结算标签重训逻辑回归。无需参数文件。批处理成功后替换 CSV。不要在每次 HTTP 请求时重跑。服务应在成功更新后重新创建查询实例，再切换读流量。

```python
from market_regime import MarketReplay
api = MarketReplay("data/market_engine_v3.csv")
result = api.get("2026-12-23")
```

返回沿用 Replay 字段。mode 为 historical_replay，代表查询已生成的收盘快照。检查 status、as_of、snapshot_end，过期或无数据时不要展示为最新预测。high_volatility_5d.probability 表示未来五个交易日年化波动超过 threshold_ann 的估计概率。direction_10d 提供 10 日方向等权组合概率，reference_only 恒为 true、仅作参考。保留 diagnostic_only。没有盘中报价、独立 HTTP 服务或交易功能。
