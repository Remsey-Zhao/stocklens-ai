#!/usr/bin/env python3
"""
StockLens AI · 港股 / 美股 universe + 重点池 screener 扫描（仅标准库 + numpy）

输出（默认写到 ../data/）:
  universe_hk.json   港股普通股（HKEX 证券清单，剔除窝轮/牛熊证/ETF 与人民币柜台）
  universe_us.json   美股普通股（Nasdaq Trader 清单，剔除 ETF/权证/优先股/单位等）
  screener_hk.json   市值前 N 只港股的趋势评分 + P(5日成本后上涨)
  screener_us.json   市值前 N 只美股的趋势评分 + P(5日成本后上涨)

用法:
  python scripts/global_scan.py --universe-only          # 只刷新两个 universe 文件
  python scripts/global_scan.py --hk-pool 10 --us-pool 20  # 小样本测试
  python scripts/global_scan.py                          # 全量（默认 HK 120 / US 600）
"""
import argparse
import io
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
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from daily_scan import (  # noqa: E402
    build_features, dataset, walk_forward_auc, fit_logistic, predict,
    compute_trends, rs_vs_bench, parse_em, parse_tx,
)

UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')
CST = timezone(timedelta(hours=8))
DATA_DIR = os.path.normpath(os.path.join(HERE, '..', 'data'))

HKEX_URL = 'https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx'
NASDAQ_LISTED_URL = 'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt'
OTHER_LISTED_URL = 'https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt'
_TX_BASE = 'https://qt.gtimg.cn/q='

_SSL = ssl._create_unverified_context()
_log_lock = threading.Lock()


def log(*a):
    with _log_lock:
        print(*a, flush=True)


def http_raw(url, timeout=15, retries=2, headers=None, gbk=False):
    last = None
    for attempt in range(retries + 1):
        try:
            h = {'User-Agent': UA, 'Accept': '*/*'}
            if headers:
                h.update(headers)
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
                raw = r.read()
            return raw.decode('gbk', errors='replace') if gbk else raw
        except Exception as e:  # noqa
            last = e
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise last


def http_json(url, timeout=15, retries=2, headers=None):
    txt = http_raw(url, timeout=timeout, retries=retries, headers=headers).decode('utf-8', errors='replace')
    return json.loads(txt)


def num(v):
    if v is None:
        return None
    s = str(v).strip()
    if s in ('', '-', '--'):
        return None
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# HK universe: HKEX ListOfSecurities.xlsx (equities only, exclude RMB counters 8xxxx)
# ---------------------------------------------------------------------------
def fetch_hkex_rows():
    raw = http_raw(HKEX_URL, timeout=50, retries=2)
    z = zipfile.ZipFile(io.BytesIO(raw))
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    rows = root.findall('.//m:sheetData/m:row', ns)
    tag = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t'

    def cellval(c):
        t = c.attrib.get('t')
        if t == 'inlineStr':
            return ''.join(x.text or '' for x in c.iter(tag))
        v = c.find('m:v', ns)
        return '' if v is None or v.text is None else v.text

    out = []
    seen = set()
    allowed_subs = ('Equity Securities (Main Board)', 'Equity Securities (GEM)', 'Investment Companies',
                    'Trading Only Securities', 'Depositary Receipts')
    for r in rows[3:]:
        cells = {}
        for c in r.findall('m:c', ns):
            col = re.match(r'[A-Z]+', c.attrib.get('r', ''))[0]
            cells[col] = cellval(c)
        code = str(cells.get('A', '')).strip()
        name = str(cells.get('B', '')).strip()
        cat = str(cells.get('C', '')).strip()
        sub = str(cells.get('D', '')).strip()
        if not code.isdigit():
            continue
        if cat != 'Equity' or sub not in allowed_subs:
            continue
        code = code.zfill(5)
        if code.startswith('8') or code.startswith('04'):
            continue  # RMB counter duplicates / HK-listed T securities (04332-04338)
        if code in seen:
            continue
        seen.add(code)
        out.append((code, name))
    return out


# ---------------------------------------------------------------------------
# US universe: Nasdaq Trader symbol directory (common stocks / ADRs only)
# ---------------------------------------------------------------------------
_US_BAD = re.compile(
    r'\b(warrants?|rights?|units?|preferred|notes?|subordinated|debentures?|contingent\s+value|'
    r'when[- ]issued|redeemable|trust\s+preferred|structured|etfs?|convertible\s+notes?)\b', re.I)


def clean_us_name(n):
    n = str(n or '').strip()
    n = re.sub(r'\s*[-–]\s*(Common Stock|Ordinary Shares?|Class [A-Z].*)$', '', n, flags=re.I)
    n = re.sub(r'\s+(Common Stock|Ordinary Shares?|American Depositary Shares.*)$', '', n, flags=re.I)
    return n.strip()[:70]


def fetch_us_rows():
    out = []
    seen = set()
    # Nasdaq-listed
    txt = http_raw(NASDAQ_LISTED_URL, timeout=20, retries=2).decode('utf-8', errors='replace')
    lines = [l for l in txt.splitlines() if l.strip()]
    hdr = lines[0].split('|')
    for ln in lines[1:]:
        if ln.startswith('File Creation'):
            continue
        p = ln.split('|')
        if len(p) < len(hdr):
            continue
        d = dict(zip(hdr, p))
        sym = d.get('Symbol', '').strip()
        name = d.get('Security Name', '').strip()
        if d.get('Test Issue') == 'Y' or d.get('ETF') == 'Y' or d.get('NextShares') == 'Y':
            continue
        if not re.match(r'^[A-Z][A-Z0-9.\-]{0,7}$', sym) or _US_BAD.search(name):
            continue
        if sym in seen:
            continue
        seen.add(sym)
        out.append((sym, name, 'OQ'))
    # Other exchanges (NYSE / NYSE American / Arca)
    txt = http_raw(OTHER_LISTED_URL, timeout=25, retries=2).decode('utf-8', errors='replace')
    lines = [l for l in txt.splitlines() if l.strip()]
    hdr = lines[0].split('|')
    ex_map = {'N': 'N', 'A': 'AM', 'P': 'AM', 'Z': 'AM', 'F': 'N'}
    for ln in lines[1:]:
        if ln.startswith('File Creation'):
            continue
        p = ln.split('|')
        if len(p) < len(hdr):
            continue
        d = dict(zip(hdr, p))
        sym = d.get('ACT Symbol', '').strip()
        name = d.get('Security Name', '').strip()
        exch = ex_map.get(d.get('Exchange', '').strip(), 'N')
        if d.get('Test Issue') == 'Y' or d.get('ETF') == 'Y':
            continue
        if not re.match(r'^[A-Z][A-Z0-9.\-]{0,7}$', sym) or _US_BAD.search(name):
            continue
        if sym in seen:
            continue
        seen.add(sym)
        out.append((sym, name, exch))
    return out


# ---------------------------------------------------------------------------
# Tencent batch quotes (HK / US)
# ---------------------------------------------------------------------------
def fetch_tx_quotes(symbols, chunk=150, workers=4):
    """symbols like 'hk00700' / 'usAAPL' → dict keyed by the same symbol string."""
    chunks = [symbols[i:i + chunk] for i in range(0, len(symbols), chunk)]

    def one(ch):
        url = _TX_BASE + ','.join(ch)
        txt = http_raw(url, timeout=15, retries=2, gbk=True)
        out = {}
        for seg in txt.split(';'):
            seg = seg.strip()
            if not seg or '="' not in seg:
                continue
            key, rest = seg.split('="', 1)
            key = key.replace('v_', '').strip()
            raw = rest.rstrip('"')
            f = raw.split('~')
            if len(f) < 50:
                continue
            if key.startswith('hk') and key[2:].isdigit():
                is_hk = True
            elif key.startswith('us'):
                is_hk = False
            else:
                continue
            d = {
                'tsym': key, 'name': f[1], 'txcode': f[2], 'price': num(f[3]), 'prevClose': num(f[4]),
                'open': num(f[5]), 'volume': num(f[6]), 'time': f[30], 'change': num(f[31]), 'pct': num(f[32]),
                'high': num(f[33]), 'low': num(f[34]), 'amount': num(f[37]) if len(f) > 37 else None,
                'pe': num(f[39]) if len(f) > 39 else None,
                'amplitude': num(f[43]) if len(f) > 43 else None,
                'totalCap': num(f[45]) if len(f) > 45 else None,
                'floatCap': num(f[44]) if len(f) > 44 else None,
                'hi52': num(f[48]) if len(f) > 48 else None,
                'lo52': num(f[49]) if len(f) > 49 else None,
            }
            if is_hk:
                d['code'] = str(f[2]).zfill(5)
                d['turnover'] = num(f[59]) if len(f) > 59 else None
                d['pb'] = num(f[47]) if len(f) > 47 else None
                d['currency'] = f[75] if len(f) > 75 else 'HKD'
            else:
                d['code'] = str(f[2]).split('.')[0]
                d['turnover'] = num(f[38]) if len(f) > 38 else None
                d['pb'] = None
                d['currency'] = f[35] if len(f) > 35 else 'USD'
            out[key] = d
        return out

    merged = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(one, ch) for ch in chunks]):
            try:
                merged.update(fut.result())
            except Exception as e:  # noqa
                log('  warn: tx batch failed', e)
    return merged


# ---------------------------------------------------------------------------
# Universe builders
# ---------------------------------------------------------------------------
def build_hk_universe():
    rows = fetch_hkex_rows()
    log(f'HKEX equities: {len(rows)}')
    quotes = fetch_tx_quotes(['hk' + c for c, _ in rows])
    stocks = []
    for code, en in rows:
        q = quotes.get('hk' + code)
        name = (q.get('name') if q and q.get('name') else en).replace(' ', ' ').strip()
        stocks.append(['hk' + code, code, name, '116.' + code, 'hk' + code])
    stocks.sort(key=lambda x: x[1])
    payload = {
        'updatedAt': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'market': 'hk', 'source': 'HKEX List of Securities + Tencent quotes',
        'count': len(stocks), 'stocks': stocks,
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, 'universe_hk.json'), 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    log(f'universe_hk.json: {len(stocks)} stocks')
    return stocks


def build_us_universe():
    rows = fetch_us_rows()
    log(f'US common stocks (directory): {len(rows)}')
    quotes = fetch_tx_quotes(['us' + s for s, _, _ in rows], chunk=120, workers=4)
    ex_mkt = {'OQ': '105', 'N': '106', 'AM': '107'}
    stocks = []
    missing = 0
    for sym, name, exch in rows:
        q = quotes.get('us' + sym)
        txcode = q.get('txcode') if q else None
        suffix = txcode.split('.', 1)[1] if txcode and '.' in txcode else None
        mkt = ex_mkt.get(suffix) or ex_mkt.get(exch, '106')
        kline_sym = 'us' + txcode if txcode else 'us' + sym
        if q is None:
            missing += 1
        disp = (q.get('name') if q and q.get('name') else clean_us_name(name))
        stocks.append(['us' + sym, sym, disp, mkt + '.' + sym, kline_sym])
    stocks.sort(key=lambda x: x[1])
    payload = {
        'updatedAt': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'market': 'us', 'source': 'Nasdaq Trader symbol directory + Tencent quotes',
        'count': len(stocks), 'missingQuotes': missing, 'stocks': stocks,
    }
    with open(os.path.join(DATA_DIR, 'universe_us.json'), 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    log(f'universe_us.json: {len(stocks)} stocks ({missing} without Tencent quote at build time)')
    return stocks


# ---------------------------------------------------------------------------
# Pool selection (top market cap via Tencent snapshot)
# ---------------------------------------------------------------------------
def select_pool(stocks, market, pool_n):
    quotes = fetch_tx_quotes([s[0] for s in stocks], chunk=150, workers=4)
    ranked = []
    for s in stocks:
        q = quotes.get(s[0])
        if not q or not q.get('price'):
            continue
        cap = q.get('totalCap')
        if cap is None:
            cap = q.get('floatCap')
        ranked.append((q['price'] > 0, cap or 0, q.get('amount') or 0, s))
    ranked.sort(key=lambda x: (x[1], x[2]), reverse=True)
    pool = [x[3] for x in ranked[:pool_n] if x[0]]
    log(f'{market} pool: top {len(pool)} of {len(stocks)} by market cap (≥1: {sum(1 for x in ranked if x[0])})')
    return pool


# ---------------------------------------------------------------------------
# Klines (Eastmoney → Tencent → Sina US JSONP)
# ---------------------------------------------------------------------------
_EM_STATE = {'fail': 0, 'skip_until': 0.0}


def fetch_kline_sina_us(symbol, datalen=800):
    try:
        url = ('https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20_x=/'
               f'US_MinKService.getDailyK?symbol={urllib.parse.quote(symbol)}')
        raw = http_raw(url, timeout=30, retries=1, headers={'Referer': 'https://stock.finance.sina.com.cn/'}).decode('utf-8', 'replace')
        m = re.search(r'=\s*\((\[.*\])\)\s*;?\s*$', raw, re.S)
        if not m:
            m = re.search(r'=\s*(\[.*\])\s*;?\s*$', raw, re.S)
        if not m:
            return None
        arr = json.loads(m.group(1))
        rows = []
        for x in arr[-datalen:]:
            rows.append([x.get('d'), x.get('o'), x.get('c'), x.get('h'), x.get('l'), x.get('v')])
        return parse_tx(rows)
    except Exception:
        return None


def fetch_kline_global(entry, market, beg=20220101):
    code, emsecid, kline_sym = entry[1], entry[3], entry[4]
    if time.time() >= _EM_STATE['skip_until']:
        try:
            url = ('https://push2his.eastmoney.com/api/qt/stock/kline/get'
                   f'?secid={emsecid}&fields1=f1,f2,f3,f4,f5,f6'
                   '&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'
                   f'&klt=101&fqt=1&beg={beg}&end=20500101&lmt=1000000')
            j = http_json(url, timeout=6, retries=0)
            kl = (j.get('data') or {}).get('klines') or []
            if len(kl) >= 120:
                _EM_STATE['fail'] = 0
                return parse_em(kl)
        except Exception:
            pass
        _EM_STATE['fail'] += 1
        if _EM_STATE['fail'] >= 5:
            _EM_STATE['skip_until'] = time.time() + 300
            log('  [kline] EM degraded -> Tencent klines for 300s')
    for host in ('https://proxy.finance.qq.com/ifzqgtimg', 'https://web.ifzq.gtimg.cn'):
        try:
            param = f'{kline_sym},day,,,640,qfq'
            j = http_json(f'{host}/appstock/app/fqkline/get?param={param}', timeout=12, retries=1)
            data = (j.get('data') or {}).get(kline_sym) or {}
            arr = data.get('qfqday') or data.get('day') or []
            d = parse_tx(arr)
            if d is not None and len(d[0]) >= 120:
                return d
        except Exception:
            continue
    if market == 'us':
        return fetch_kline_sina_us(code)
    return None


def load_global_benchmark(market):
    try:
        if market == 'hk':
            url = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/kline/kline?param=hkHSI,day,,,640'
            j = http_json(url, timeout=15, retries=2)
            dd = (j.get('data') or {}).get('hkHSI') or {}
            arr = dd.get('day') or []
        else:
            url = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get?param=usSPY.AM,day,,,640,qfq'
            j = http_json(url, timeout=15, retries=2)
            dd = (j.get('data') or {}).get('usSPY.AM') or {}
            arr = dd.get('qfqday') or dd.get('day') or []
        if len(arr) >= 100:
            dates = [str(a[0])[:10] for a in arr]
            closes = np.array([float(a[2]) for a in arr])
            return dates, closes
    except Exception as e:  # noqa
        log(f'WARN benchmark {market} failed: {e}')
    return None


# ---------------------------------------------------------------------------
# Analysis (same methodology as daily_scan.py; no A-share one-word-board rule)
# ---------------------------------------------------------------------------
def analyze_global(entry, market, bench, horizon, hurdle, min_train=180):
    data = fetch_kline_global(entry, market)
    if data is None:
        return None
    dates, O, H, L, C, V = data
    if len(C) < 150:
        return None
    ind = build_features(dates, O, H, L, C, V)
    F = ind['F']
    latest = F[-1]
    if not np.all(np.isfinite(latest)):
        return None
    X, y, meta = dataset(dates, O, C, F, horizon, hurdle)
    trend_d, trend_w, trend_m = compute_trends(dates, C, F, ind)
    rs20 = rs_vs_bench(dates, C, bench, 20)
    rs60 = rs_vs_bench(dates, C, bench, 60)
    p_up, auc, n_oos = None, None, 0
    if len(X) >= min_train + 24 and 0 < int(y.sum()) < len(y):
        auc, n_oos = walk_forward_auc(X, y, horizon)
        m = fit_logistic(X[-min(620, len(X)):], y[-min(620, len(y)):], epochs=260)
        p_up = predict(m, latest)
    trend_pts = (trend_d + trend_w + trend_m + 3) / 6.0
    prob_pts = min(1.0, max(0.0, (p_up - 0.42) / 0.2)) if p_up is not None else 0.5
    rs20_pts = min(1.0, max(0.0, ((rs20 if rs20 is not None else 0.0) * 100 + 6) / 12.0))
    rs60_pts = min(1.0, max(0.0, ((rs60 if rs60 is not None else 0.0) * 100 + 12) / 24.0))
    score = 100.0 * (0.30 * trend_pts + 0.40 * prob_pts + 0.15 * rs20_pts + 0.15 * rs60_pts)
    if auc is not None and auc < 0.52:
        score = 50.0 + (score - 50.0) * 0.6
    score = int(round(min(100, max(0, score))))
    regime = '上升趋势' if trend_d == 1 else '下降趋势' if trend_d == -1 else '震荡'
    out = {
        'score': score,
        'up': None if p_up is None else round(p_up, 4),
        'auc': None if auc is None else round(auc, 4),
        'oos': int(n_oos),
        'regime': regime,
        'daily': trend_d, 'weekly': trend_w, 'monthly': trend_m,
        'rs20': None if rs20 is None else round(rs20, 4),
        'rs60': None if rs60 is None else round(rs60, 4),
        'close': round(float(C[-1]), 3),
        'date': dates[-1],
    }
    return entry[1], out


def scan_market(market, pool_n, workers=6, horizon=5, cost=0.0008):
    uni_path = os.path.join(DATA_DIR, f'universe_{market}.json')
    with open(uni_path, encoding='utf-8') as f:
        uni = json.load(f)
    stocks = uni.get('stocks') or []
    pool = select_pool(stocks, market, pool_n)
    bench = load_global_benchmark(market)
    if bench is None:
        log(f'WARN benchmark {market} unavailable; relative strength will be null')
    hurdle = 2.0 * cost
    results, failed = {}, 0
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(analyze_global, e, market, bench, horizon, hurdle): e for e in pool}
        for fut in as_completed(futs):
            done += 1
            try:
                r = fut.result()
                if r is not None:
                    results[r[0]] = r[1]
                else:
                    failed += 1
            except Exception:
                failed += 1
            if done % 20 == 0 or done == len(pool):
                log(f'  [{market}] {done}/{len(pool)} done · ok={len(results)} failed={failed} · {time.time() - t0:.0f}s')
    aucs = [v['auc'] for v in results.values() if v.get('auc') is not None]
    auc_med = round(float(np.median(aucs)), 4) if aucs else None
    latest = [v['date'] for v in results.values() if v.get('date')]
    trade_date = max(latest) if latest else None
    top = sorted(((k, v) for k, v in results.items() if v.get('up') is not None and v.get('auc') is not None),
                 key=lambda kv: (-kv[1]['score'], -kv[1]['auc']))[:30]
    payload = {
        'generatedAt': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'market': market,
        'tradeDate': trade_date,
        'horizon': horizon,
        'hurdle': round(hurdle, 5),
        'universe': len(pool),
        'universeTotal': len(stocks),
        'pool': f'top {pool_n} by market cap',
        'covered': len(results),
        'aucMedian': auc_med,
        'top': [k for k, _ in top],
        'stocks': results,
    }
    out_path = os.path.join(DATA_DIR, f'screener_{market}.json')
    tmp = out_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, out_path)
    log(f'wrote {out_path}: covered={len(results)}/{len(pool)} failed={failed} tradeDate={trade_date} aucMedian={auc_med} in {time.time() - t0:.0f}s')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--universe-only', action='store_true')
    ap.add_argument('--skip-universe', action='store_true')
    ap.add_argument('--market', choices=['hk', 'us', 'all'], default='all')
    ap.add_argument('--hk-pool', type=int, default=120)
    ap.add_argument('--us-pool', type=int, default=600)
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--horizon', type=int, default=5)
    ap.add_argument('--cost', type=float, default=0.0008)
    args = ap.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    if not args.skip_universe:
        if args.market in ('hk', 'all'):
            build_hk_universe()
        if args.market in ('us', 'all'):
            build_us_universe()
    if args.universe_only:
        return
    if args.market in ('hk', 'all'):
        scan_market('hk', args.hk_pool, workers=args.workers, horizon=args.horizon, cost=args.cost)
    if args.market in ('us', 'all'):
        scan_market('us', args.us_pool, workers=args.workers, horizon=args.horizon, cost=args.cost)


if __name__ == '__main__':
    main()
