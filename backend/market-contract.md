# 沪深300量化与研报观点数据契约

## 市场数据 market.v1

通过 `GET /api/market/regime?as_of=2026-12-24T15%3A00%3A00%2B08%3A00` 读取。以北京时间 18 点为日快照可用时间。只给日期表示回放该日已发布快照。研报联查使用带时区的完整截止时刻。

| 字段 | 解释 |
|---|---|
| index | 000300，沪深300 |
| status / current_interpretation_allowed | 仅 ok 且允许当期解读时可用于同步判断 |
| requested_as_of / actual_as_of / fallback_used | 按发布规则转换后的日期、实际快照时刻、是否再次向前回退 |
| trend / trend_days | 当前趋势及持续交易日数 |
| risk_20d / volatility_20d_ann | 20 日波动档位及年化波动率 |
| high_volatility_5d | 未来 5 日年化波动超过 threshold_ann 的概率 probability，以及历史频率 historical_rate |
| direction_10d | 当期方向对象或 null。缺数据、错日、滞后时不得用其他字段替代 |

方向模型采用原 v3 的 M1、M4、M5、M6 等权输出。T 为信号日，目标事件为 T+11 收盘价严格高于 T+1 收盘价。probability 是上涨概率，base_rate 是当月首个交易日前已经兑现的 2011 年以来同口径历史上涨比例。reference_only 固定为 true。model_version、target、as_of 和 source 标明模型、事件、时点及来源。

API 的概率是 0 到 1 的小数。界面将概率乘 100 后保留两位，差值从未舍入的原始值计算并标注百分点。未上涨包含持平。以显示值 50% 为界标记偏涨、均衡和偏弱。模型相对基准的优势未达统计显著。

每日批处理从新 v3 包内的四份历史输入开始，更新中证500、上证50日线、十年国债收益率和沪深300月度滚动市盈率。收益率沿用最多向前填充 5 日再滞后 2 日的规则，月度 PE 到下月末才可用。补充数据不可用时仍可更新风险列，保留相同日期的历史方向值，缺失日期留空。原 15 列快照可读，新版生成 17 列。

## 观点输入 investment-view.v1

`GET /api/cases/{case_id}/versions/{version_id}/investment-view` 根据指定版本生成可复核的草案。市场数据从同一时点截取，单独放在 market 下。facts 仅选取已核验且引用仍准入的公司披露，每条都保留原版本的 claim_id 和 evidence_ids。stance 反映报告完整性，timing 描述大盘，next_check 指向下一次核验事件。草案不评估个股估值。

提交 `POST /api/runs` 时使用 verify 模式，另传 `"reference_report":{"case_id":"CASE-001","version_id":"V2"}`。公司与截止时间必须与该版本一致。服务端重新生成并冻结上下文，供假设、反证、情景及风险任务使用。输出保存在 BLK-MARKET-CONTEXT 的 meta.investment_view。大盘不进入公司证据池，原研报事实需重新取证，指数方向不替代盈利假设或个股收益预测。

extensions.personal_utility 与 extensions.portfolio_risk 预留为 null。本版本不调用相关模块，也不参与评分或生成仓位。
