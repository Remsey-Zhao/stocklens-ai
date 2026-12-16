# StockLens AI · A 股 / 港股 / 美股 全盘实时 · 事件信号 · 趋势与风险分析

免费直连全球全市场行情的分析页面 + 内部情报工作台：**A 股 / 港股 / 美股 全盘实时快照 · 市场广度 · 行业板块 · 涨停池 · 个股分时与 nowcast · 多周期趋势 · Walk-forward 模型与样本外回测 · 公开公告事件信号 · 仅内部登录的情报台账**。公开行情无需 API Key；内部情报通过 Netlify Functions + Netlify Blobs 多设备同步。

- 线上地址（旧）：https://remsey-zhao.github.io/stocklens-ai/
- Netlify 部署后地址：以 Netlify 分配的域名 / 自定义域名为准
- 单文件前端：`index.html`（构建产物，零外部依赖）

## 功能

### 1. 全球全盘实时（默认视图：A 股 / 港股 / 美股 三市场切换）
- **市场切换**：顶部切换 **A 股（5,582 只）/ 港股（2,785 只）/ 美股（5,873 只）**，各市场独立状态与指标；交易时段自动轮询，非交易时段停止并保留快照。
- **港股 / 美股实时视图**：指数条（恒生指数 / 恒生科技 / 国企指数；道琼斯 / 纳斯达克 / 标普 500 / 纳指 100）、市场广度与情绪、领涨股 Top6、全盘表格（搜索 / 排序：涨跌幅·成交额·成交量·总市值·换手·振幅·盘面强度分·模型趋势评分；筛选：自选 / 涨超 5% / 跌超 5% / 成交额 > 1 亿 / 换手 > 2% / 模型看多；分页 / CSV 导出）；大盘趋势分别用恒生指数与标普 500（SPY 代理）判断。
- **A 股全盘实时**（`#marketA`，保持不变）：
- **全盘快照**：约 5,500+ 只 A 股（沪深主板 / 创业板 / 科创板 / 北交所）实时行情表，支持搜索、行业筛选、排序（涨跌幅 / 成交额 / 量比 / 换手 / 主力净流入 / 60 日涨跌 / 盘面强度分 / 模型趋势评分 / 事件信号分）、快捷筛选与**事件类型筛选**（近 30 天有事件、近 90 天有事件、产能扩张、研发管线、订单中标、资本运作、高管变动、业绩、风险提示）。
- **事件信号列**：显示公开公告事件的类型标签与「事件信号分（0–100，50=中性）」，悬停可看近 30/90 天事件数与最新事件日期。
- **市场广度与情绪**：上涨 / 下跌 / 平盘家数、涨停 / 跌停（含东财涨停池）、涨跌幅中位数、两市成交额、涨跌分布、触板未封、规则化情绪温度（0–100）。
- **大盘趋势**：沪深 300 日线规则（收盘 / SMA20 / SMA60 / SMA20 斜率），20/60 日涨跌、年化波动、距 60 日高点回撤。
- **涨停池**：当日涨停家数、连板高度、封单额与行业。
- **行业板块**：行业涨跌幅排行（点击可筛选下方个股）。
- **每日模型列**：`data/screener.json` 提供每只股票的「趋势评分（0–100）」「P(5 日成本后上涨)」「OOS AUC」「多周期趋势 / 相对强弱」，并支持「模型看多」筛选。
- **自选股**：星标保存在浏览器 localStorage；**CSV 导出**当前筛选结果（含事件信号字段）。

### 2. 个股深度分析（A 股 / 港股 / 美股 统一输入，免 Key）
- 左侧「A/港/美股实时」**一个输入框自动识别市场**：A 股 6 位（600519）、港股 4–5 位或 `.HK`（00700 / 0700.HK）、美股 ticker（AAPL / NVDA / BRK.B）。
  - 港股 / 美股：实时报价（东财 → 腾讯）、前复权日线（东财 → 腾讯，美股再兜底新浪 JSONP，约 640 根）、分时（港股：东财 / 腾讯，1 分钟 241 点；美股：东财 trends2 稀疏时自动忽略，可用 Twelve Data 备用）；盘中同样用最新价重算指标与概率（nowcast）；相对强弱基准：港股→恒生指数、美股→标普 500；非 A 股不启用「一字涨停不可买」规则。
  - 「事件与情报」tab 的公开公告事件目前只覆盖 A 股，港美股会显示说明；内部情报仍按代码关联。
- **盘中分时** tab：1 分钟分时（241 点）+ 均价 VWAP + 昨收线 + 成交量；盘中状态（量比、换手、振幅、日内区间位置、5 分钟动量、相对 VWAP 偏离）；**盘中 nowcast**（用最新价临时替换今日收盘价重算特征与概率：「若现在收盘，P(涨)=xx%」，15:00 后以收盘数据为准）。
- **事件与情报** tab：公开事件时间线（日期、类型、偏多/偏空、公告链接、事件信号分）；下方显示关联该公司的**内部情报**（仅登录后可见，不参与模型）。
- **多周期趋势**：日 / 周 / 月趋势共振 + 相对沪深 300 强弱（20 / 60 日）。
- **AI 模型** tab：L2 正则逻辑回归、12 个价量特征、概率校准（不加类别权重）、Walk-forward 样本外指标（准确率 / 基线 / AUC / Brier / 平均预测概率 vs 实际上涨率 / 精确率 / 召回率）、特征贡献。
- **回测** tab：策略净值 vs 买入持有；年化、Sharpe、Sortino、Calmar、最大回撤、年化波动、胜率、单笔最差、盈亏比、换仓次数；交易明细。
- **数据** tab：数据质量检查（缺失 / 重复 / OHLC 逻辑 / 零成交量 / 极端波动）、预览、信号与清洗数据导出。
- 保留 CSV 上传 / 粘贴 / 示例数据 / 美股港股（Twelve Data，自带 Key）。

### 3. 事件与情报（第三视图）
- **公开事件流**：汇总近 90 天公开公告事件（`data/signals.json`），支持按时间范围（7/30/90 天）、事件类型、关键词/代码/公司搜索；点击公司可跳转个股深度分析。
- **内部情报台**（仅登录）：录入、编辑、删除、搜索、按类型/状态筛选、导出 CSV、导出/导入 JSON 备份；管理员可添加/删除账号（每人独立账号，记录谁录入）；修改密码；退出登录。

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
| 公开公告事件 | `np-anotice-stock.eastmoney.com/api/security/ann`（按日期分块分页，带限速） | 巨潮资讯 `www.cninfo.com.cn/new/hisAnnouncement/query`（按天分页，自动降速重试） |
| 港股 / 美股实时快照与指数 | 腾讯行情 `qt.gtimg.cn/q=hk00700,...` / `q=usAAPL,...`（按 `data/universe_hk.json` / `universe_us.json` 批量 150 只/次，GBK 解码） | 无（腾讯批量为主源；单只报价可回退东财 `secid=116.00700` / `105.AAPL`） |
| 港股 / 美股日 K | 东财 `push2his`（`secid=116.xxxxx` / `105.AAPL` 等，可达时优先，全历史） | 腾讯 `fqkline`（`hk00700` / `usAAPL.OQ`，约 640 根，域名 `proxy.finance.qq.com` → `web.ifzq.gtimg.cn`）；美股再兜底新浪 JSONP `US_MinKService.getDailyK` |
| 港股 / 美股分时 | 东财 `trends2`（港股 / 美股 `secid`） | 港股：腾讯 `minute/query?code=hk00700`；美股：暂不可用（可用 Twelve Data 备用 Key） |
| 港股 / 美股 universe 与重点池模型 | `data/universe_hk.json`（HKEX 清单，剔除窝轮/牛熊证/ETF/人民币柜台/04xxxx T 证券）、`data/universe_us.json`（Nasdaq Trader 清单，剔除 ETF/权证/优先股等）；`screener_hk.json`（市值前 120）、`screener_us.json`（市值前 600） | `scripts/global_scan.py` 每日刷新（腾讯快照选池 + 日线扫描） |

**说明**：这些是公开但非官方文档接口，可能延迟、限流或调整字段；页面会自动多源回退并在顶部提示当前数据源与缺失字段。若东方财富不可达，全盘表格中的「主力净流入 / 60 日涨跌 / 5 分钟涨跌 / 行业」显示 —，其余字段（最新价、涨跌幅、量比、换手、振幅、成交额、盘面强度分）正常可用。

## 公开事件信号（`scripts/signals_scan.py`）

只用 Python 标准库，无需额外依赖：

```bash
python scripts/signals_scan.py --days 90 --rate 4 --workers 4 --out data/signals.json
python scripts/signals_scan.py --days 7 --cache-dir /tmp/sl_signals_cache   # 小范围测试（支持断点缓存）
```

- **只使用公开披露的公告**（东财公告接口为主，被限流时自动切换巨潮资讯并降速重试；403/567 时跳过东财 10 分钟）；按日期分块、分页拉取，按 `(代码, 日期, 类型, 标题)` 去重。
- **关键词规则分类**（透明可审计，见脚本内正则）：
  - `expansion` 产能扩张（新基地 / 生产基地 / 投产 / 试生产 / 达产 / 扩产 / 扩建 / 开工建设 / 试车等）
  - `rd` 研发管线（研发中心 / 临床 / 注册证 / 获批 / 发明专利等）
  - `order` 订单中标（中标 / 中选 / 重大合同 / 框架协议 / 战略合作 / 订单等）
  - `capital` 资本运作（定增 / 可转债 / 回购 / 股权激励 / 员工持股 / 并购 / 重组 / 分红等）
  - `mgmt` 高管变动（董事长 / 总经理 / 总裁 / 财务总监 / 董秘 / 副总 / 实控人 / 控制权等离任、聘任、变更）
  - `performance` 业绩（预告 / 快报 / 预增 / 预减 / 预亏 / 扭亏）
  - `risk` 风险提示（立案 / 调查 / 处罚 / 诉讼 / 退市风险 / 资金占用 / 冻结 / 逾期 / 减持 / 质押等）
- 例行公告（法律意见书、核查意见、股东大会/董事会通知、募集资金置换/现金管理、可转债转股价、减持进展、评级报告等）会被过滤；同公司同类型同日只保留最强的一条参与计分。
- **事件信号分**：`50 + clamp(Σ 极性 × 强度 × 类型权重 × exp(-距今天数/30), -50, 50) × 8`，范围 0–100，50 = 中性；偏多 +、偏空 −。仅为规则化公告提示，**不是涨跌预测**。
- 输出 `data/signals.json`：
  `{generatedAt, windowDays, source, rule, typeLabels, polarityLabels, count, rawCount, covered, recent:[{c,n,d,t,p,s,title,art,u?}], byCode:{code:{n,score,n30,n90,latest,types,events:[{d,t,p,s,title,art,u?}]}}}`。
- 当前仓库内快照：约 12,000 条事件 / 4,009 只 / 覆盖 2026-09-18 至 2026-12-15（90 天）；东财公告接口被限流期间由巨潮资讯补齐（`u` 字段为巨潮公告 PDF 链接，其余为东财公告详情页）。
- 支持 `--base data/signals.json`：在已有快照基础上只补扫更早的日期段（用于限流导致部分日期缺失时续补，先写 `--out data/signals.json.new` 验证后再替换更稳妥）。

## 内部情报台（仅内部 · 不参与模型预测）

### 架构
- 前端：`index.html`（第三视图「事件与情报」的登录 + 表单 + 列表）。
- 后端：`netlify/lib/intel-api.mjs`（核心逻辑）+ 6 个独立 Netlify Functions：`netlify/functions/{login,logout,me,password,users,intel}.mjs`，每个用精确 `config.path`（`/api/login` 等）暴露，不依赖 `req.url` 的路径解析。
- 存储：**Netlify Blobs**（服务端键值存储，每设备实时同步；记录键 `i:{id}`，用户键 `u:{username}`），**不写入 Git 仓库**。
- 本地开发服务器：`scripts/intel_dev.mjs`（静态文件 + `/api/*` 路由到同一个 Function，内存存储，无需 Netlify 账号）。

### 本地预览
```bash
node scripts/intel_dev.mjs                 # http://127.0.0.1:8899 · 内存存储
INTEL_ADMIN_PASSWORD=yourpass PORT=8899 node scripts/intel_dev.mjs
```
- 未设置 `INTEL_ADMIN_PASSWORD` 时本地默认密码 `intel-dev-pass`（用户名 `admin`），仅用于本机测试，数据保存在进程内存中，重启清空。
- 纯静态服务器（如 `python3 -m http.server`）下页面公开部分正常，但「内部情报台」会提示「内部服务未连接」。

### 部署到 Netlify（多人多设备）
1. 把仓库推到 GitHub，在 Netlify 后台 **Add new site → Import an existing project** 选择该仓库（Base directory 留空；`netlify.toml` 已配置 `publish = "."` 与 `functions = "netlify/functions"`，无需构建命令）。
2. 在 Netlify → Site configuration → Environment variables 设置：
   - `INTEL_ADMIN_PASSWORD`（**必填**，首次登录时用它自动初始化管理员账号）
   - `INTEL_ADMIN_USER`（可选，默认 `admin`）
   - `INTEL_SESSION_SECRET`（可选；不填会自动生成并存入 Blobs）
3. 触发部署后，打开站点 → 「事件与情报」→ 用管理员账号登录 → 在「账号管理」为每位情报人员创建独立账号（成员/管理员）。
4. 整站密码：可在 Netlify 后台开启 Password Protection（视套餐支持）；即使不开，内部情报 API 也有独立登录鉴权，数据不会出现在静态文件里。

### 接口一览（`/api/*`，除登录外均需会话 Cookie）
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/login` | 登录（用户名+密码，限流 8 次失败/10 分钟） |
| POST | `/api/logout` | 退出 |
| GET | `/api/me` | 当前用户 / 是否已初始化管理员 |
| POST | `/api/password` | 修改自己的密码 |
| GET / POST / DELETE | `/api/users` | 管理员：列账号 / 添加账号 / 删除账号（`?username=`） |
| GET / POST / PUT / DELETE | `/api/intel` | 情报列表（可 `?code=600519`）/ 新增 / 更新（body 带 `id`）/ 删除（`?id=`，仅创建者或管理员） |

- 安全：密码 `scrypt` 加盐哈希；会话为 HMAC-SHA256 签名的 HttpOnly Cookie（7 天）；写操作校验同源 Origin；角色 `admin` / `member`。
- 情报字段：`company`（必填）、`code`、`type`（`new_role` 新增岗位 / `expansion` 新基地或扩产 / `production` 投产或量产 / `financing` 融资并购 / `mgmt` 高管变动 / `other` 其他）、`roleTitle`、`background`、`level`、`location`、`headcount`、`stage`、`source`、`confidentiality`（`confidential`/`internal`/`public`）、`status`（`open`/`following`/`done`/`dropped`）、`date`、`notes`，以及服务端自动记录的 `createdBy/createdByName/createdAt/updatedBy/updatedAt`。

### 合规边界（请务必遵守）
- **未公开信息只能留在内部情报台账**，用于 BD 优先级、人才地图、候选人 mapping 与见客户前准备；**不进入个股评分、模型、回测，不用于买卖建议或对外传播**。
- 公开事件信号只来自已公开披露的公告；两类数据在存储、接口与界面上完全隔离。
- 即使网页加了密码，未公开重大信息的法律定性不变；请勿把客户私下告知的扩产 / 新基地 / 高管变动等信息用于股票交易、推荐或预测。

## 每日数据更新（`daily_scan.py` + `signals_scan.py`）

仓库内已带 `data/universe.json`（全部 A 股代码表）、`data/screener.json`、`data/signals.json` 与工作流模板 `scripts/daily-workflow.yml`：

- 启用 GitHub Actions 自动扫描（需 token 有 `workflow` scope；若 `git push` 提示 OAuth App 无 workflow 权限，先执行 `gh auth refresh -s workflow`，或直接在 GitHub 网页端创建 `.github/workflows/daily.yml`）：
  ```bash
  mkdir -p .github/workflows && cp scripts/daily-workflow.yml .github/workflows/daily.yml
  git add .github/workflows/daily.yml && git commit -m "Enable daily A-share scan" && git push
  ```
  启用后每个工作日 15:20（北京时间）自动运行 `scripts/daily_scan.py`（A 股模型数据）、`scripts/signals_scan.py`（公开事件信号）与 `scripts/global_scan.py`（港股 / 美股 universe + 重点池模型），刷新 `data/` 下对应 JSON，归档 `data/history/{tradeDate}.json` 并提交；Netlify 连接仓库后会自动重新部署。
- 也可本地手动运行：

```bash
pip install numpy
python scripts/daily_scan.py --universe-only      # 只刷新股票代码表（约 1 分钟）
python scripts/daily_scan.py --workers 8          # 全盘模型扫描（约 15–35 分钟，视接口速度）
python scripts/daily_scan.py --limit 30           # 小样本冒烟测试
python scripts/signals_scan.py --days 90 --rate 4 --workers 4 --cache-dir /tmp/sl_signals_cache   # 公开公告事件信号
python scripts/global_scan.py --universe-only    # 只刷新港股/美股代码表（universe_hk/us.json）
python scripts/global_scan.py --hk-pool 10 --us-pool 20   # 小样本测试
python scripts/global_scan.py                    # 港股 top120 + 美股 top600 重点池模型（约 1–2 分钟）
```

`daily_scan.py` 只用 Python 标准库 + numpy：
- 每只股票取前复权日线（东方财富 → 腾讯 → 新浪兜底），计算 12 个日线特征、日/周/月趋势、相对沪深 300 强弱；
- 标签：t 日收盘出信号 → **t+1 开盘买入 → t+1+h 开盘卖出**，扣除双边成本（默认 0.08%/边）后是否为正；
- Walk-forward（滚动窗口 620、purge h 日、无类别加权）得到 OOS AUC，最后训练模型给出最新 P(5 日上涨)；
- 综合趋势评分（0–100）= 30% 多周期趋势 + 40% 模型概率 + 30% 相对强弱（低 AUC 会向 50 收缩）；
- 输出 `data/screener.json`：`{generatedAt, tradeDate, horizon, hurdle, universe, covered, aucMedian, top, stocks:{code:{score, up, auc, oos, regime, daily, weekly, monthly, rs20, rs60, close, date}}}`。
- 仓库内已带一份全盘结果：`covered 5,493 / 5,582`（其余 89 只为 2026 年新上市、历史不足 150 个交易日，按规则不输出模型值）；每 400 只落盘一次检查点，中断后用 `--resume` 续跑。
- 港股 / 美股：`data/screener_hk.json`（港股 top 120 市值池，覆盖约 114/120）、`data/screener_us.json`（美股 top 600 市值池，覆盖约 593/600）；与 A 股同一套特征 / 标签 / walk-forward 口径，RS 基准分别为恒生指数与标普 500（SPY）。

## 模型口径与边界

- 特征：1/5/20 日收益、RSI(14)、MACD 柱、价格/SMA20、价格/SMA60、20 日波动率、成交量 Z 值、ATR/价格、60 日回撤、日内振幅。
- 标签与成交：**次日开盘成交**（不再用当日收盘价同时产生信号与成交），按持有期开盘到开盘计算收益并扣除双边成本；一字涨停（开盘涨幅 ≥ 9.5% 且 high=low）视为不可买入并在回测中跳过。
- 概率：去掉类别加权，逻辑回归输出保持自然频率口径（平均预测概率 vs 实际上涨率可直接对照）。
- 回测：非重叠抽样（每 h 日取一个信号）、换仓成本、与买入持有对比；指标含 Sharpe（无风险 1.5%）、Sortino、Calmar、最大回撤、年化波动、胜率、单笔最差、盈亏比。
- 事件信号：规则化公开公告提示（类型 × 极性 × 强度 × 时间衰减），不是涨跌预测；未做事件研究回测前不进入模型。
- 边界：未处理滑点与冲击成本、分红税、ST/停牌/新股细节、融资融券；样本外表现不代表未来，不构成投资建议。

## 本地开发（可选）

- 前端源码在仓库外 `src/`（`template.html` + `style.css` + `app.js` + `ashare.js` + `intel.js`），由 `scripts/build.py` 构建生成 `site/index.html`；仓库根目录 `index.html` 是构建产物。
- 本地开发：`node scripts/intel_dev.mjs`（带 API + 内存存储）或任意静态服务器（仅公开部分）。
- 依赖：`npm install`（仅 Netlify Functions 需要 `@netlify/blobs`；本地内存模式无需安装）。

## 声明

本工具仅用于研究与教育，不构成投资建议。行情与公告数据来自第三方公开接口，请自行核对；任何模型都无法保证未来收益。
