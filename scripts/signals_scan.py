#!/usr/bin/env python3
"""
StockLens AI · 公开事件信号扫描（只用 Python 标准库）

从东方财富公开公告接口抓取最近 N 天的 A 股公告，按关键词规则分类、打分，
输出 data/signals.json 给前端「事件与情报」使用。

重要边界：
  - 只使用公开披露的公告（不含任何未公开信息）。
  - 事件信号分是规则化的公告提示，不是涨跌预测，也不构成投资建议。

用法:
  python3 scripts/signals_scan.py                       # 最近 90 天 → data/signals.json
  python3 scripts/signals_scan.py --days 30 --out data/signals.json
"""
import argparse
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')
CST = timezone(timedelta(hours=8))
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.normpath(os.path.join(HERE, '..', 'data'))
ANN_API = 'https://np-anotice-stock.eastmoney.com/api/security/ann'

TYPE_LABELS = {
    'expansion': '产能扩张',
    'rd': '研发管线',
    'order': '订单中标',
    'capital': '资本运作',
    'mgmt': '高管变动',
    'performance': '业绩',
    'risk': '风险提示',
}
TYPE_WEIGHTS = {
    'expansion': 1.0, 'rd': 0.9, 'order': 0.9, 'capital': 0.8,
    'mgmt': 0.7, 'performance': 0.9, 'risk': 1.0,
}
POLARITY_LABELS = {-1: '偏空', 0: '中性', 1: '偏多'}
MAX_EVENTS_PER_CODE = 16
MAX_RECENT = 800

log_lock = threading.Lock()


def log(*a):
    with log_lock:
        print(*a, flush=True)


_SSL_CTX = None


def ssl_ctx():
    global _SSL_CTX
    if _SSL_CTX is None:
        try:
            _SSL_CTX = ssl.create_default_context()
        except Exception:
            _SSL_CTX = ssl._create_unverified_context()
    return _SSL_CTX


_PACE = {'lock': threading.Lock(), 'next': 0.0, 'interval': 0.0}


def _pace():
    """Global request pacer so we stay under the public announcement API's rate limit."""
    interval = _PACE['interval']
    if interval <= 0:
        return
    with _PACE['lock']:
        now = time.monotonic()
        slot = max(now, _PACE['next'])
        _PACE['next'] = slot + interval
    wait = slot - time.monotonic()
    if wait > 0:
        time.sleep(wait)


def http_json(url, timeout=15, retries=3):
    last = None
    for attempt in range(retries):
        try:
            _pace()
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx()) as r:
                raw = r.read()
            return json.loads(raw.decode('utf-8', errors='replace'))
        except Exception as e:  # noqa
            last = e
            try:
                # macOS Python builds without CA bundle: retry unverified once
                if 'CERTIFICATE_VERIFY_FAILED' in str(e):
                    global _SSL_CTX
                    _SSL_CTX = ssl._create_unverified_context()
                    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json'})
                    with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as r:
                        return json.loads(r.read().decode('utf-8', errors='replace'))
            except Exception as e2:
                last = e2
            msg = str(e).lower()
            if '567' in msg:
                raise  # anti-crawl block: caller falls back to cninfo instead of retrying
            if '429' in msg or 'timed out' in msg or 'reset' in msg or 'remote end closed' in msg:
                time.sleep(min(6.0, 1.5 + 1.5 * attempt))
            else:
                time.sleep(0.4 * (2 ** attempt))
    raise last


# ---------------------------------------------------------------------------
# Classification (rule-based, transparent)
# ---------------------------------------------------------------------------
RE_NOISE = re.compile(
    r'法律意见书|核查意见|独立董事.{0,6}意见|监事会.{0,6}意见|审计报告|内部控制|'
    r'募集资金.{0,14}(置换|现金管理|专户|结项|补流|补充流动资金|等额|存放|注销|专项报告|使用情况)|'
    r'(使用|归还|补充).{0,10}闲置募集资金|募集资金.{0,6}暂时补|'
    r'转股价格|转股结果|可转债.{0,6}(付息|赎回|回售|转股)|不向下修正|向下修正|'
    r'股票交易异常波动|股票交易风险提示|'
    r'(股东大会|董事会|监事会).{0,6}(决议|通知|会议资料|会议材料|换届)|'
    r'会议决议公告|会议通知|议程|章程|议事规则|工作细则|管理制度|'
    r'业绩说明会|网上说明会|投资者关系活动|接待调研|'
    r'简式权益变动报告书|详式权益变动报告书|'
    r'(回购|增持|减持).{0,10}进展公告|'
    r'前十名股东|前十大股东|前10名股东|回购股份事项.{0,24}股东|'
    r'独立董事候选人|独立董事提名人|独立董事声明|'
    r'职工代表监事|监事.{0,8}辞职|'
    r'(回购注销|注销部分).{0,12}限制性股票|限制性股票.{0,8}回购注销|'
    r'限制性股票.{0,8}(价格调整|授予价格)|调整.{0,6}授予价格|'
    r'购买理财产品|现金管理|委托理财|结构性存款|'
    r'对外担保|反担保|'
    r'变更.{0,8}办公地址|变更.{0,6}注册地址|修订.{0,4}公司章程|注册资本|'
    r'股票期权.{0,8}行权|'
    r'会计政策|会计估计|计提资产减值准备|核销|'
    r'资信评级|信用评级|评级机构|中证鹏元|联合资信|跟踪评级|'
    r'资产评估|评估报告|房地产估价|出售资产|购置资产|资产收购报告书|'
    r'董事.{0,2}候选人|董事候选人声明'
)
# 募集资金 + 募投项目类公告大多为资金管理例行公告；真实扩产通常含下列强词。
RE_EXPANSION_STRONG = re.compile(
    r'新基地|生产基地|新厂|新生产线|生产线建设|扩产|扩建|扩能|新增产能|产能建设|投产|试生产|达产|'
    r'开工建设|试车|产业化项目|生产装置|车间建设')

RE_RISK = re.compile(
    r'立案|调查|行政处罚|处罚决定|诉讼|仲裁|退市风险|终止上市|风险警示|实施其他风险警示|'
    r'冻结|违规担保|资金占用|逾期|债务违约|违约|重整|破产|责令改正|监管函|警示函|通报批评|'
    r'公开谴责|被实施|风险提示|亏损扩大|下修|计提.{0,8}减值|'
    r'股东.{0,6}减持|减持股份|减持计划|股份质押|补充质押|平仓风险|被动减持|'
    r'终止回购|终止.{0,6}激励|取消.{0,6}发行|终止.{0,6}发行|终止.{0,6}重组|终止.{0,6}合作|'
    r'终止.{0,6}投资|终止.{0,6}合同|终止.{0,6}项目')
RE_MGMT = re.compile(
    r'(董事长|总经理|总裁|财务总监|财务负责人|董事会秘书|副总经理|副总裁|总工程师|首席[^，。；]{0,6}官|'
    r'核心技术人员|实际控制人|控股股东).{0,16}(辞职|离职|请辞|离任|辞任|不再担任|届满|变更|聘任|选举|任命|补选|逝世)|'
    r'(辞职|离职|请辞|离任|辞任|不再担任|聘任|选举|任命|补选).{0,16}(董事长|总经理|总裁|财务总监|财务负责人|董事会秘书|副总经理|副总裁|总工程师|实际控制人)|'
    r'控制权(拟)?变更|实际控制人(拟)?变更|控股股东(拟)?变更|董事长.{0,6}选举|选举.{0,6}董事长')
RE_CAPITAL = re.compile(
    r'定向增发|向特定对象发行|向不特定对象发行|可转换公司债券|可转债|回购(公司)?股份|股份回购|回购方案|'
    r'股权激励|限制性股票|员工持股|重大资产重组|资产重组|收购[^，。；]{0,12}(股权|资产|公司)|'
    r'对外投资|增资扩股|吸收合并|资产置换|分拆上市|发行股份购买资产|并购|要约收购|利润分配|分红|派息')
RE_EXPANSION = re.compile(
    r'新基地|生产基地|新厂|新生产线|生产线建设|扩产|扩建|扩能|新增产能|产能建设|投产|试生产|达产|'
    r'募投项目|募集资金投资项目|项目投资|新建项目|建设项目|技术改造|技改|开工建设|试车|产业化项目|'
    r'产能扩张|生产装置|车间建设|对外投资.{0,12}(建设|项目)|投资建设')
RE_RD = re.compile(
    r'研发中心|研发机构|研究院|研究所|临床试验|药物临床|临床研究|通过.{0,10}一致性评价|注册证|'
    r'医疗器械注册|药品注册|获批上市|获得.{0,10}批准|受理通知书|优先审评|突破性疗法|'
    r'发明专利|专利证书|实用新型|新药|创新药|疫苗|适应症|取得.{0,8}专利')
RE_ORDER = re.compile(
    r'中标|中选|预中标|成交结果|成交通知书|签订.{0,16}(重大合同|供货|采购|战略合作|框架协议)|'
    r'重大合同|框架协议|战略合作|供货协议|采购协议|采购订单|订单|定点通知|供应商')
RE_ORDER_NOISE = re.compile(r'租赁|担保|借款|授信|理财|存款|贷款|反担保|关联交易|保荐|持续督导')
RE_PERF = re.compile(
    r'业绩预告|业绩快报|业绩预增|业绩预减|业绩预亏|扭亏为盈|预增|预亏|预减|'
    r'(净利润|利润总额|归母净利润|营业收入).{0,12}(同比增长|同比下降|增长|下降|扭亏|亏损|减少)')


def classify(title):
    """Return (type, polarity, strength) or None if the title isn't a material event."""
    t = title.strip()
    if RE_NOISE.search(t):
        return None

    # --- risk / negative events (highest priority) ---
    if RE_RISK.search(t):
        strength = 3 if re.search(r'立案|调查|行政处罚|处罚决定|退市|风险警示|违规担保|资金占用|债务违约|违约|'
                                  r'重整|破产|警示函|公开谴责|责令改正|冻结|亏损扩大', t) else 2
        if re.search(r'股东.{0,6}减持|减持股份|减持计划|股份质押|补充质押|平仓风险|被动减持|下修|'
                     r'计提.{0,8}减值', t) and not re.search(r'立案|调查|处罚|退市|风险警示|违规担保|资金占用|'
                                                            r'违约|重整|破产|冻结', t):
            strength = 1
        return ('risk', -1, strength)

    # --- management changes (senior roles only) ---
    if RE_MGMT.search(t):
        if re.search(r'实际控制人|控制权', t) and re.search(r'变更', t):
            return ('mgmt', 0, 2)
        if re.search(r'辞职|离职|请辞|离任|辞任|不再担任|逝世', t):
            senior = bool(re.search(r'董事长|总经理|总裁|财务总监|财务负责人|董事会秘书|实际控制人', t))
            return ('mgmt', -1 if senior else 0, 2 if senior else 1)
        if re.search(r'聘任|选举|任命|补选', t):
            senior = bool(re.search(r'董事长|总经理|总裁|财务总监|财务负责人|董事会秘书', t))
            return ('mgmt', 0, 2 if senior else 1)
        return ('mgmt', 0, 1)

    # --- capital actions ---
    if RE_CAPITAL.search(t):
        if re.search(r'定向增发|向特定对象发行|向不特定对象发行|可转换公司债券|可转债|发行股份购买资产|分拆上市', t):
            return ('capital', 0, 2)
        if re.search(r'重大资产重组|资产重组|收购|并购|要约收购|吸收合并|资产置换', t):
            return ('capital', 1, 2)
        if re.search(r'回购|股权激励|限制性股票|员工持股|分红|派息|利润分配', t):
            return ('capital', 1, 2)
        return ('capital', 0, 1)

    # --- capacity expansion ---
    if RE_EXPANSION.search(t):
        if ('募集资金' in t or '募投项目' in t) and not RE_EXPANSION_STRONG.search(t):
            return None
        if re.search(r'延期|终止|取消|暂缓|失败|结项|变更|调整', t):
            return None
        if re.search(r'进展公告', t):
            return None
        strength = 3 if RE_EXPANSION_STRONG.search(t) else 2
        return ('expansion', 1, strength)

    # --- R&D / pipeline ---
    if RE_RD.search(t):
        if re.search(r'终止|失败|未通过|撤回|暂停', t):
            return ('rd', -1, 2)
        if re.search(r'发明专利|专利证书|实用新型|取得.{0,8}专利', t):
            return ('rd', 1, 1)
        strength = 3 if re.search(r'获批上市|药品注册|注册证|获批|获得.{0,10}批准|受理通知书|通过.{0,10}一致性评价', t) else 2
        return ('rd', 1, strength)

    # --- orders / contracts ---
    if RE_ORDER.search(t):
        if RE_ORDER_NOISE.search(t):
            return None
        if re.search(r'终止|取消|解除|未中标|落标', t):
            return ('order', -1, 2)
        strength = 3 if re.search(r'中标|中选|重大合同|成交通知书|定点通知', t) else 2
        return ('order', 1, strength)

    # --- earnings pre-announcements ---
    if RE_PERF.search(t):
        if re.search(r'预亏|预减|亏损|下降|减少', t):
            return ('performance', -1, 2)
        if re.search(r'预增|扭亏|增长|上升', t):
            return ('performance', 1, 2)
        return ('performance', 0, 1)

    return None


def clean_title(title):
    t = re.sub(r'\s+', ' ', str(title or '')).strip()
    return t[:160]


def announcement_url(code, art_code):
    return f'https://data.eastmoney.com/notices/detail/{code}/{art_code}.html'


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------
def fetch_page(begin, end, page_index, page_size=100):
    q = urllib.parse.urlencode({
        'sr': -1, 'page_size': page_size, 'page_index': page_index,
        'ann_type': 'A', 'client_source': 'web', 'f_node': 0, 's_node': 0,
        'begin_time': begin, 'end_time': end,
    })
    j = http_json(f'{ANN_API}?{q}', timeout=15, retries=3)
    data = (j or {}).get('data') or {}
    lst = data.get('list') or []
    return int(data.get('total_hits') or 0), lst


def scan_range(begin, end, workers, universe):
    """Fetch all announcement pages in [begin, end]; return matched raw events."""
    total, first = fetch_page(begin, end, 1)
    if not first:
        return []
    pages = max(1, min(400, math.ceil(total / 100)))
    items = list(first)
    if pages > 1:
        rest = list(range(2, pages + 1))
        failed = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(fetch_page, begin, end, p): p for p in rest}
            for fut in as_completed(futs):
                try:
                    _, lst = fut.result()
                    items.extend(lst)
                except Exception:
                    failed += 1
        if failed > max(3, int(pages * 0.05)):
            raise RuntimeError(f'{failed}/{pages} pages failed')
    events = []
    for it in items:
        title = clean_title(it.get('title'))
        if not title:
            continue
        cls = classify(title)
        if not cls:
            continue
        etype, polarity, strength = cls
        d_raw = str(it.get('display_time') or it.get('notice_date') or '')
        date = d_raw[:10]
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
            continue
        art = str(it.get('art_code') or '')
        for c in (it.get('codes') or []):
            code = str(c.get('stock_code') or '')
            if not re.match(r'^\d{6}$', code) or code not in universe:
                continue
            events.append({
                'c': code,
                'n': str(c.get('short_name') or universe[code]),
                'd': date,
                't': etype,
                'p': polarity,
                's': strength,
                'title': title,
                'art': art,
            })
    return events


CNINFO_API = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
CNINFO_PAGE_SIZE = 30


def cninfo_page(begin, end, page_index):
    form = urllib.parse.urlencode({
        'pageNum': page_index, 'pageSize': CNINFO_PAGE_SIZE, 'column': 'szse',
        'tabName': 'fulltext', 'plate': '', 'stock': '', 'searchkey': '',
        'secDate': '', 'tdate': '', 'type': '', 'trade': '', 'seDate': f'{begin}~{end}',
    }).encode()
    headers = {
        'User-Agent': UA, 'Accept': 'application/json, text/javascript, */*; q=0.01',
        'Referer': 'https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice',
        'X-Requested-With': 'XMLHttpRequest',
        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
    }
    last = None
    for attempt in range(2):
        try:
            _pace()
            req = urllib.request.Request(CNINFO_API, data=form, headers=headers)
            with urllib.request.urlopen(req, timeout=15, context=ssl_ctx()) as r:
                j = json.loads(r.read().decode('utf-8', errors='replace'))
            return int(j.get('totalRecordNum') or 0), (j.get('announcements') or [])
        except Exception as e:  # noqa
            last = e
            if 'CERTIFICATE_VERIFY_FAILED' in str(e):
                global _SSL_CTX
                _SSL_CTX = ssl._create_unverified_context()
                continue
            if '403' in str(e):
                raise  # rate limited: let the chunk-level retry back off
            time.sleep(1.0 + attempt * 2)
    raise last


def scan_range_cninfo(begin, end, workers, universe):
    """Fallback source: cninfo (巨潮资讯) full-text announcement query.
    cninfo paginates only ~100 pages (3,000 items) per query, so we scan day by day."""
    d0 = datetime.strptime(begin, '%Y-%m-%d').date()
    d1 = datetime.strptime(end, '%Y-%m-%d').date()
    days = []
    cur = d0
    while cur <= d1:
        days.append(cur.strftime('%Y-%m-%d'))
        cur += timedelta(days=1)
    items = []
    for day in days:
        total, first = cninfo_page(day, day, 1)
        if not first:
            continue
        pages = max(1, min(100, math.ceil(total / CNINFO_PAGE_SIZE)))
        if total > CNINFO_PAGE_SIZE * 100:
            log(f'  WARN cninfo {day}: {total} records exceed 100-page cap; partial coverage')
        items.extend(first)
        if pages > 1:
            failed = 0
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(cninfo_page, day, day, p): p for p in range(2, pages + 1)}
                for fut in as_completed(futs):
                    try:
                        _, lst = fut.result()
                        items.extend(lst)
                    except Exception:
                        failed += 1
            if failed > max(3, int(pages * 0.08)):
                raise RuntimeError(f'cninfo {day}: {failed}/{pages} pages failed')
    events = []
    seen_ids = set()
    for it in items:
        aid = str(it.get('announcementId') or '')
        if aid and aid in seen_ids:
            continue
        if aid:
            seen_ids.add(aid)
        title = clean_title(it.get('announcementTitle') or it.get('shortTitle') or '')
        if not title:
            continue
        cls = classify(title)
        if not cls:
            continue
        etype, polarity, strength = cls
        try:
            dt = datetime.fromtimestamp(int(it.get('announcementTime')) / 1000.0, tz=CST)
        except Exception:
            continue
        code = str(it.get('secCode') or '')
        if not re.match(r'^\d{6}$', code) or code not in universe:
            continue
        adj = str(it.get('adjunctUrl') or '').lstrip('/')
        ev = {
            'c': code, 'n': str(it.get('secName') or universe[code]), 'd': dt.strftime('%Y-%m-%d'),
            't': etype, 'p': polarity, 's': strength, 'title': title, 'art': aid,
        }
        if adj:
            ev['u'] = 'https://static.cninfo.com.cn/' + adj
        events.append(ev)
    return events


def chunk_ranges(days, chunk_days, today):
    cut = today - timedelta(days=days - 1)
    ranges = []
    cur = cut
    while cur <= today:
        end = min(today, cur + timedelta(days=chunk_days - 1))
        ranges.append((cur.strftime('%Y-%m-%d'), end.strftime('%Y-%m-%d')))
        cur = end + timedelta(days=1)
    return ranges[::-1]  # newest chunk first


def aggregate_events(matched, today, days, now, used_sources):
    """Aggregate deduped raw events into the signals.json payload."""
    today_dt = datetime.combine(today, datetime.min.time())
    by_code = {}
    matched.sort(key=lambda e: (e['d'], e.get('art') or ''), reverse=True)
    for e in matched:
        b = by_code.setdefault(e['c'], {'n': e['n'], 'events': [], '_seen': set()})
        k = (e['d'], e['t'], e['title'][:60])
        if k in b['_seen']:
            continue
        b['_seen'].add(k)
        b['events'].append(e)

    out_codes = {}
    for code, b in by_code.items():
        # Collapse multiple announcements of the same type on the same day (e.g. 回购报告书 + 通知债权人):
        # keep the strongest/most directional one so routine companion filings don't inflate the score.
        uniq_map = {}
        for e in b['events']:
            key = (e['d'], e['t'])
            w = (1 if e['p'] != 0 else 0) * 100 + abs(e['p']) * 10 + e['s']
            prev = uniq_map.get(key)
            if prev is None or w > prev[0]:
                uniq_map[key] = (w, e)
        evs = [v[1] for v in uniq_map.values()]
        evs.sort(key=lambda e: (e['d'], e.get('art') or ''), reverse=True)
        evs = evs[:MAX_EVENTS_PER_CODE]
        raw = 0.0
        n30 = 0
        type_score = {}
        for e in evs:
            try:
                ed = datetime.strptime(e['d'], '%Y-%m-%d')
            except Exception:
                continue
            age = max(0, (today_dt - ed).days)
            if age <= 30:
                n30 += 1
            decay = math.exp(-age / 30.0)
            w = e['p'] * e['s'] * TYPE_WEIGHTS.get(e['t'], 0.8) * decay
            raw += w
            if e['p'] != 0:
                type_score[e['t']] = type_score.get(e['t'], 0.0) + abs(w)
        score = int(round(max(0.0, min(100.0, 50.0 + raw * 8.0))))
        top_types = [k for k, _ in sorted(type_score.items(), key=lambda kv: -kv[1])[:3]]
        if not top_types:
            seen_t = []
            for e in evs:
                if e['t'] not in seen_t:
                    seen_t.append(e['t'])
            top_types = seen_t[:3]
        latest = evs[0]
        out_codes[code] = {
            'n': b['n'],
            'score': score,
            'n30': n30,
            'n90': len(evs),
            'latest': latest['d'],
            'types': top_types,
            'events': [dict(
                d=e['d'], t=e['t'], p=e['p'], s=e['s'], title=e['title'], art=e.get('art') or '',
                **({'u': e['u']} if e.get('u') else {}),
            ) for e in evs],
        }

    flat = []
    for code, v in out_codes.items():
        for e in v['events']:
            item = {'c': code, 'n': v['n'], 'd': e['d'], 't': e['t'], 'p': e['p'], 's': e['s'], 'title': e['title'], 'art': e['art']}
            if e.get('u'):
                item['u'] = e['u']
            flat.append(item)
    flat.sort(key=lambda e: (e['d'], e.get('art') or ''), reverse=True)
    recent = flat[:MAX_RECENT]
    stored = sum(len(v['events']) for v in out_codes.values())
    return {
        'generatedAt': now.strftime('%Y-%m-%d %H:%M:%S'),
        'windowDays': days,
        'source': '公开公告：东方财富公告接口为主' + ('，巨潮资讯兜底' if 'cninfo' in used_sources else ''),
        'rule': '关键词规则分类；事件信号分=50+近期加权（类型×极性×强度×30日时间衰减）×8，范围0–100，同公司同类型同日只取最强一条；仅为公开公告提示，不是涨跌预测。',
        'typeLabels': TYPE_LABELS,
        'polarityLabels': {str(k): v for k, v in POLARITY_LABELS.items()},
        'count': stored,
        'rawCount': len(matched),
        'covered': len(out_codes),
        'recent': recent,
        'byCode': out_codes,
    }


def build_signals(days=90, workers=4, chunk_days=7, today=None, cache_dir=None, base_path=None):
    now = datetime.now(CST)
    today = today or now.date()
    universe_path = os.path.join(DATA_DIR, 'universe.json')
    universe = {}
    if os.path.exists(universe_path):
        with open(universe_path, encoding='utf-8') as f:
            uj = json.load(f)
        universe = {s[1]: s[2] for s in (uj.get('stocks') or []) if len(s) >= 3}
    ranges = chunk_ranges(days, chunk_days, today)
    t0 = time.time()
    seen = set()
    matched = []
    used_sources = set()
    base_min = None
    if base_path and os.path.exists(base_path):
        try:
            with open(base_path, encoding='utf-8') as f:
                base = json.load(f)
            for code, v in (base.get('byCode') or {}).items():
                for e in (v.get('events') or []):
                    if not all(k in e for k in ('d', 't', 'p', 's', 'title')):
                        continue
                    ev = {'c': code, 'n': v.get('n', code), 'd': e['d'], 't': e['t'], 'p': e['p'], 's': e['s'],
                          'title': e['title'], 'art': e.get('art') or ''}
                    if e.get('u'):
                        ev['u'] = e['u']
                    matched.append(ev)
                    seen.add((ev['c'], ev['d'], ev['t'], ev['title'][:60]))
                    if base_min is None or ev['d'] < base_min:
                        base_min = ev['d']
            log(f'base {base_path}: {len(matched)} events, earliest {base_min}; will only scan ranges ending before {base_min}')
        except Exception as e:
            log(f'WARN could not load base {base_path}: {e}')
            matched = []; seen.clear(); base_min = None
    em_skip_until = 0.0
    for i, (begin, end) in enumerate(ranges):
        if base_min and end >= base_min:
            continue  # already covered by the base snapshot
        evs = None
        src = ''
        cpath = os.path.join(cache_dir, f'{begin}_{end}.json') if cache_dir else None
        if cpath and os.path.exists(cpath):
            try:
                with open(cpath, encoding='utf-8') as f:
                    cached = json.load(f)
                if isinstance(cached, dict) and isinstance(cached.get('events'), list):
                    evs = cached['events']; src = 'cache:' + str(cached.get('src') or '')
                    used_sources.add(str(cached.get('src') or ''))
            except Exception:
                evs = None
        if evs is None:
            # Primary: Eastmoney announcement API (one retry on transient errors; skip 10min after an anti-crawl 567)
            if time.time() >= em_skip_until:
                for attempt in range(2):
                    try:
                        evs = scan_range(begin, end, workers if attempt == 0 else max(2, workers - 2), universe)
                        src = 'em'
                        break
                    except Exception as e:
                        if attempt == 0 and '567' not in str(e):
                            log(f'  EM chunk {begin}..{end} error ({e}); retry in 4s')
                            time.sleep(4)
                        else:
                            em_skip_until = time.time() + 600
                            log(f'  EM unavailable ({e}); fallback to cninfo (skip EM for 10min)')
                            break
            # Fallback: cninfo full-text announcements (slower; backs off on throttling/403)
            if evs is None:
                for attempt in range(5):
                    try:
                        evs = scan_range_cninfo(begin, end, workers if attempt == 0 else max(2, workers - 2), universe)
                        src = 'cninfo'
                        break
                    except Exception as e:
                        if attempt < 4:
                            wait = (45 + attempt * 40) if '403' in str(e) else (12 + attempt * 18)
                            log(f'  cninfo chunk {begin}..{end} error ({e}); retry in {wait}s')
                            time.sleep(wait)
                        else:
                            log(f'WARN chunk {begin}..{end} failed on all sources: {e}')
            if evs is not None and cpath:
                try:
                    os.makedirs(cache_dir, exist_ok=True)
                    tmpc = cpath + '.tmp'
                    with open(tmpc, 'w', encoding='utf-8') as f:
                        json.dump({'src': src, 'events': evs}, f, ensure_ascii=False, separators=(',', ':'))
                    os.replace(tmpc, cpath)
                except Exception as ce:
                    log(f'  warn: cache write failed: {ce}')
        if evs is None:
            continue
        used_sources.add(src)
        added = 0
        for e in evs:
            key = (e['c'], e['d'], e['t'], e['title'][:60])
            if key in seen:
                continue
            seen.add(key)
            matched.append(e)
            added += 1
        log(f'  chunk {begin}..{end} [{src}] ({i + 1}/{len(ranges)}): +{added} events · total {len(matched)} · {time.time() - t0:.0f}s')

    return aggregate_events(matched, today, days, now, used_sources)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=90, help='trailing calendar days to scan (default 90)')
    ap.add_argument('--chunk-days', type=int, default=7)
    ap.add_argument('--workers', type=int, default=4, help='concurrent page fetches per chunk')
    ap.add_argument('--rate', type=float, default=4.0, help='max requests per second (pacing; 0 = unlimited)')
    ap.add_argument('--cache-dir', default='', help='optional dir to cache per-chunk scan results (resumable)')
    ap.add_argument('--base', default='', help='existing signals.json to merge with (only ranges before its earliest event are re-scanned)')
    ap.add_argument('--out', default=os.path.join(DATA_DIR, 'signals.json'))
    args = ap.parse_args()

    _PACE['interval'] = (1.0 / args.rate) if args.rate and args.rate > 0 else 0.0
    payload = build_signals(days=args.days, workers=args.workers, chunk_days=args.chunk_days,
                            cache_dir=(args.cache_dir or None), base_path=(args.base or None))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = args.out + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, args.out)
    size = os.path.getsize(args.out)
    log(f'wrote {args.out}: {size:,} bytes · {payload["count"]} events · {payload["covered"]} codes · window {args.days}d')


if __name__ == '__main__':
    main()
