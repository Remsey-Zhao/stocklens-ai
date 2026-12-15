# StockLens AI · A 股全盘实时与趋势分析

免费直连 A 股全市场行情的本地分析页面：**全盘实时快照 · 市场广度 · 行业板块 · 涨停池 · 个股分时与 nowcast · 多周期趋势 · Walk-forward 模型与样本外回测**。无需 API Key、无需后端，数据只在浏览器内计算。

- 线上地址：https://remsey-zhao.github.io/stocklens-ai/
- 单文件应用：`index.html`（零外部依赖，直接打开或用任意静态服务器托管）

## 功能

### 1. A 股全盘实时（默认视图）
- **全盘快照**：约 5,500+ 只 A 股（沪深主板 / 创业板 / 科创板 / 北交所）实时行情表，支持搜索、行业筛选、排序（涨跌幅 / 成交额 / 量比 / 换手 / 主力净流入 / 60 日涨跌 / 盘面强度分 / 模型趋势评分）与 9 个快捷筛选（自选、涨幅 > 5%、涨停、跌停、量比 > 2、主力净流入、模型看多等）。
- **市场广度与情绪**：上涨 / 下跌 / 平盘家数、涨停 / 跌停（含东财涨停池）、涨跌幅中位数、两市成交额、涨跌分布、触板未封、规则化情绪温度（0–100）。
- **大盘趋势**：沪深 300 日线规则（收盘 / SMA20 / SMA60 / SMA20 斜率），20/60 日涨跌、年化波动、距 60 日高点回撤。
- **涨停池**：当日涨停家数、连板高度、封单额与行业。
- **行业板块**：行业涨跌幅排行（点击可筛选下方个股）。
- **每日模型列**：`data/screener.json` 提供每只股票的「趋势评分（0–100）」「P(5 日成本后上涨)」「OOS AUC」「多周期趋势 / 相对强弱」，并支持「模型看多」筛选。
- **自选股**：星标保存在浏览器 localStorage；**CSV 导出**当前筛选结果。

### 2. 个股深度分析
- 左侧「A股实时」输入 6 位代码（600519 / 000001 / 300750 / 688981…）即可加载：实时报价 + 前复权日线 + 分时。
- **盘中分时** tab：1 分钟分时（241 点）+ 均价 VWAP + 昨收线 + 成交量；盘中状态（量比、换手、振幅、日内区间位置、5 分钟动量、相对 VWAP 偏离）；**盘中 nowcast**（用最新价临时替换今日收盘价重算特征与概率：「若现在收盘，P(涨)=xx%」，15:00 后以收盘数据为准）。
- **多周期趋势**：日 / 周 / 月趋势共振 + 相对沪深 300 强弱（20 / 60 日）。
- **AI 模型** tab：L2 正则逻辑回归、12 个价量特征、概率校准（不加类别权重）、Walk-forward 样本外指标（准确率 / 基线 / AUC / Brier / 平均预测概率 vs 实际上涨率 / 精确率 / 召回率）、特征贡献。
- **回测** tab：策略净值 vs 买入持有；年化、Sharpe、Sortino、Calmar、最大回撤、年化波动、胜率、单笔最差、盈亏比、换仓次数；交易明细。
- **数据** tab：数据质量检查（缺失 / 重复 / OHLC 逻辑 / 零成交量 / 极端波动）、预览、信号与清洗数据导出。
- 保留 CSV 上传 / 粘贴 / 示例数据 / 美股港股（Twelve Data，自带 Key）。

## 数据来源（免费公开接口，无需 Key）

| 用途 | 主源（东方财富） | 备用源（自动回退） |
|---|---|---|
| 全盘快照 | `push2.eastmoney.com/api/qt/clist/get`（分页 100，共约 60 页） | **腾讯行情** `qt.gtimg.cn/q=...`（按 `data/universe.json` 批量 200 只/次）+ `data/universe.json`；再兜底新浪 |
| 指数 / 批量报价 | `push2.eastmoney.com/api/qt/ulist.np/get` | 腾讯 `qt.gtimg.cn` |
| 个股实时报价 | `push2.eastmoney.com/api/qt/stock/get` | 腾讯 `qt.gtimg.cn`（GBK 解码） |
| 日 K 线（前复权） | `push2his.eastmoney.com/api/qt/stock/kline/get?klt=101&fqt=1` | 腾讯 `proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get`（约 641 根，备用 `web.ifzq.gtimg.cn`）；北交所等再兜底新浪 `quotes.sina.cn/.../getKLineData`（JSONP，约 800 根） |
| 分时（1 分钟） | `push2.eastmoney.com/api/qt/stock/trends2/get` | 腾讯 `proxy.finance.qq.com/ifzqgtimg/appstock/app/minute/query` |
| 涨停 / 跌停池 | `push2ex.eastmoney.com/getTopicZTPool` / `getTopicDTPool` | 广度中用涨跌停规则近似计算 |
| 行业板块 | `push2.eastmoney.com/api/qt/clist/get?fs=m:90+t:2` | 备用源无行业板块（接口恢复后自动显示） |

**说明**：这些是公开但非官方文档接口，可能延迟、限流或调整字段；页面会自动多源回退并在顶部提示当前数据源与缺失字段。若东方财富不可达，全盘表格中的「主力净流入 / 60 日涨跌 / 5 分钟涨跌 / 行业」显示 —，其余字段（最新价、涨跌幅、量比、换手、振幅、成交额、盘面强度分）正常可用。

## 每日模型数据（可选但推荐）

仓库内已带 `data/universe.json`（全部 A 股代码表）与工作流模板 `scripts/daily-workflow.yml`：

- 启用 GitHub Actions 自动扫描（需 token 有 `workflow` scope；若 `git push` 提示 OAuth App 无 workflow 权限，先执行 `gh auth refresh -s workflow`，或直接在 GitHub 网页端创建 `.github/workflows/daily.yml`）：
  ```bash
  mkdir -p .github/workflows && cp scripts/daily-workflow.yml .github/workflows/daily.yml
  git add .github/workflows/daily.yml && git commit -m "Enable daily A-share scan" && git push
  ```
  启用后每个工作日 15:20（北京时间）自动运行 `scripts/daily_scan.py`，刷新 `data/universe.json` 与 `data/screener.json`，归档 `data/history/{tradeDate}.json` 并提交。
- 也可本地手动运行：

```bash
pip install numpy
python scripts/daily_scan.py --universe-only      # 只刷新股票代码表（约 1 分钟）
python scripts/daily_scan.py --workers 10         # 全盘扫描（约 15–30 分钟，视接口速度）
python scripts/daily_scan.py --limit 30           # 小样本冒烟测试
```

`daily_scan.py` 只用 Python 标准库 + numpy：
- 每只股票取前复权日线（东方财富优先、腾讯兜底），计算 12 个日线特征、日/周/月趋势、相对沪深 300 强弱；
- 标签：t 日收盘出信号 → **t+1 开盘买入 → t+1+h 开盘卖出**，扣除双边成本（默认 0.08%/边）后是否为正；
- Walk-forward（滚动窗口 620、purge h 日、无类别加权）得到 OOS AUC，最后训练模型给出最新 P(5 日上涨)；
- 综合趋势评分（0–100）= 30% 多周期趋势 + 40% 模型概率 + 30% 相对强弱（低 AUC 会向 50 收缩）；
- 输出 `data/screener.json`：`{generatedAt, tradeDate, horizon, hurdle, universe, covered, aucMedian, top, stocks:{code:{score, up, auc, oos, regime, daily, weekly, monthly, rs20, rs60, close, date}}}`。
- 仓库内已带一份全盘结果：`covered 5,493 / 5,582`（其余 89 只为 2026 年新上市、历史不足 150 个交易日，按规则不输出模型值）；每 400 只落盘一次检查点，中断后用 `--resume` 续跑。

## 模型口径与边界

- 特征：1/5/20 日收益、RSI(14)、MACD 柱、价格/SMA20、价格/SMA60、20 日波动率、成交量 Z 值、ATR/价格、60 日回撤、日内振幅。
- 标签与成交：**次日开盘成交**（不再用当日收盘价同时产生信号与成交），按持有期开盘到开盘计算收益并扣除双边成本；一字涨停（开盘涨幅 ≥ 9.5% 且 high=low）视为不可买入并在回测中跳过。
- 概率：去掉类别加权，逻辑回归输出保持自然频率口径（平均预测概率 vs 实际上涨率可直接对照）。
- 回测：非重叠抽样（每 h 日取一个信号）、换仓成本、与买入持有对比；指标含 Sharpe（无风险 1.5%）、Sortino、Calmar、最大回撤、年化波动、胜率、单笔最差、盈亏比。
- 边界：未处理滑点与冲击成本、分红税、ST/停牌/新股细节、融资融券；样本外表现不代表未来，不构成投资建议。

## 本地开发（可选）

仓库根目录的 `index.html` 是构建产物（源码由外部 `src/` 模板 + `app.js` + `ashare.js` + `style.css` 生成）。直接修改 `index.html` 也能运行；数据文件在 `data/` 下。

## 声明

本工具仅用于研究与教育，不构成投资建议。行情数据来自第三方公开接口，请自行核对；任何模型都无法保证未来收益。
