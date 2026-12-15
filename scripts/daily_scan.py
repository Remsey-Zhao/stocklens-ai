#!/usr/bin/env python3
"""
StockLens AI · A-share daily scanner (std-lib + numpy only).

Outputs (written next to this script's ../data/):
  - universe.json  : all A-share symbols/codes/names (source: Tencent rank API, full refresh)
  - screener.json  : per-stock multi-timeframe trend score + calibrated 5-day probability
                     computed with walk-forward logistic regression, next-open execution,
                     cost-after labels and purge.

Usage:
  python3 scripts/daily_scan.py --universe-only          # only refresh universe.json (fast)
  python3 scripts/daily_scan.py --limit 30               # smoke test on 30 stocks
  python3 scripts/daily_scan.py --workers 8              # full scan (~5,500 stocks)
Options:
  --horizon 5      prediction horizon in trading days
  --cost 0.0008    one-way cost (round-trip hurdle = 2 * cost)
  --out data/screener.json
  --universe data/universe.json
  --no-universe    skip refreshing universe.json
"""
import argparse
import json
import math
import os
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

import numpy as np

UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')
CST = timezone(timedelta(hours=8))
DATA_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data'))
_print_lock = threading.Lock()


def log(*a):
    with _print_lock:
        print(*a, flush=True)


_SSL_CTX = None


def _get_ssl_ctx():
    """Default TLS context; fall back to an unverified context on macOS Python builds without CA certs."""
    global _SSL_CTX
    if _SSL_CTX is None:
        import ssl
        try:
            ctx = ssl.create_default_context()
            test = urllib.request.urlopen(urllib.request.Request('https://qt.gtimg.cn/q=sh000001',
                                          headers={'User-Agent': UA}), timeout=8, context=ctx)
            test.read(16)
            _SSL_CTX = ctx
        except Exception:
            _SSL_CTX = ssl._create_unverified_context()
    return _SSL_CTX


def http_get(url, timeout=15, retries=3, gbk=False):
    last = None
    for attempt in range(retries):
        try:
            import ssl
            ctx = _get_ssl_ctx()
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'})
            try:
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    raw = r.read()
            except ssl.SSLCertVerificationError:
                ctx = ssl._create_unverified_context()
                global _SSL_CTX
                _SSL_CTX = ctx
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    raw = r.read()
            return raw.decode('gbk', errors='replace') if gbk else raw.decode('utf-8', errors='replace')
        except Exception as e:  # noqa
            last = e
            time.sleep(0.4 * (2 ** attempt))
    raise last


def http_json(url, **kw):
    return json.loads(http_get(url, **kw))


# ----------------------------------------------------------------------------
# Universe (Tencent rank API, paginated 100 per request; includes SH/SZ/BJ)
# ----------------------------------------------------------------------------
def fetch_universe():
    out, offset, count, total = [], 0, 100, None
    for _ in range(120):
        url = ('https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList'
               f'?_appver=11.1.0&board_code=aStock&sort_type=price&direct=down&offset={offset}&count={count}')
        j = http_json(url, timeout=15)
        d = j.get('data') or {}
        rl = d.get('rank_list') or []
        if total is None:
            total = int(d.get('total') or 0)
        if not rl:
            break
        for r in rl:
            sym = str(r.get('code') or '')
            if len(sym) >= 8 and sym[:2] in ('sh', 'sz', 'bj'):
                out.append([sym, sym[2:], str(r.get('name') or '')])
        offset += len(rl)
        if total and offset >= total:
            break
    seen, res = set(), []
    for s in out:
        if s[1] in seen:
            continue
        seen.add(s[1])
        res.append(s)
    res.sort(key=lambda x: x[1])
    return res


def build_universe_file():
    stocks = fetch_universe()
    payload = {
        'updatedAt': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'source': 'tencent-rank',
        'count': len(stocks),
        'stocks': stocks,
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, 'universe.json'), 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    log(f'universe: {len(stocks)} stocks saved -> data/universe.json')
    return stocks


# ----------------------------------------------------------------------------
# Market data
# ----------------------------------------------------------------------------
def is_bj(code):
    return code.startswith(('4', '8', '92'))


def secid(code):
    if is_bj(code):
        return '0.' + code
    return ('1.' if code[0] in '69' else '0.') + code


def tx_symbol(code):
    if is_bj(code):
        return 'bj' + code
    if code[0] in '69':
        return 'sh' + code
    return 'sz' + code


_EM_STATE = {'fail': 0, 'skip_until': 0.0}
_TX_STATE = {'fail': 0, 'skip_until': 0.0}


def fetch_kline(code, beg=20220101):
    """Primary: Eastmoney qfq daily kline; fallback: Tencent qfq kline (~641 bars).
    After 6 consecutive EM failures, Tencent becomes primary for 180s to avoid timeout stalls."""
    if time.time() >= _EM_STATE['skip_until']:
        try:
            url = ('https://push2his.eastmoney.com/api/qt/stock/kline/get'
                   f'?secid={secid(code)}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'
                   f'&klt=101&fqt=1&beg={beg}&end=20500101&lmt=1000000')
            j = http_json(url, timeout=6, retries=0)
            kl = (j.get('data') or {}).get('klines') or []
            if len(kl) >= 120:
                _EM_STATE['fail'] = 0
                return parse_em(kl)
        except Exception:
            pass
        _EM_STATE['fail'] += 1
        if _EM_STATE['fail'] >= 6:
            _EM_STATE['skip_until'] = time.time() + 180
            log(f'[kline] EM degraded -> Tencent primary for 180s (from {code})')
    sym = tx_symbol(code)
    if time.time() >= _TX_STATE['skip_until']:
        got = None
        for host in ('https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get',
                     'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'):
            try:
                url = f'{host}?param={sym},day,,,641,qfq'
                j = http_json(url, timeout=10, retries=0)
                d = (j.get('data') or {}).get(sym) or {}
                arr = d.get('qfqday') or d.get('day') or []
                if len(arr) >= 120:
                    got = parse_tx(arr)
                    break
            except Exception:
                continue
        if got is not None:
            _TX_STATE['fail'] = 0
            return got
        _TX_STATE['fail'] += 1
        if _TX_STATE['fail'] >= 4:
            _TX_STATE['skip_until'] = time.time() + 180
            log(f'[kline] Tencent degraded -> Sina primary for 180s (from {code})')
    return fetch_kline_sina(code)


def fetch_kline_sina(code, datalen=800):
    """Sina qfq daily kline (third fallback; server-side only, needs Referer)."""
    try:
        url = ('https://quotes.sina.cn/cn/api/openapi.php/CN_MarketDataService.getKLineData'
               f'?symbol={tx_symbol(code)}&scale=240&ma=no&datalen={datalen}')
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://finance.sina.com.cn/'})
        with urllib.request.urlopen(req, timeout=12, context=_get_ssl_ctx()) as r:
            j = json.loads(r.read().decode('utf-8', errors='replace'))
        arr = (j.get('result') or {}).get('data') or []
        rows = []
        for x in arr:
            try:
                rows.append({
                    'date': str(x['day'])[:10], 'open': float(x['open']), 'high': float(x['high']),
                    'low': float(x['low']), 'close': float(x['close']), 'volume': float(x.get('volume') or 0) / 100.0,
                })
            except Exception:
                continue
        if len(rows) < 120:
            return None
        rows.sort(key=lambda r: r['date'])
        return parse_tx([[r['date'], r['open'], r['close'], r['high'], r['low'], r['volume']] for r in rows])
    except Exception:
        return None


def parse_em(kl):
    dates, O, H, L, C, V = [], [], [], [], [], []
    for line in kl:
        a = line.split(',')
        if len(a) < 6:
            continue
        try:
            d = a[0][:10]
            o, c, h, l, v = float(a[1]), float(a[2]), float(a[3]), float(a[4]), float(a[5])
        except Exception:
            continue
        if not (c > 0) or not math.isfinite(c):
            continue
        dates.append(d)
        O.append(o)
        H.append(max(h, o, c))
        L.append(min(l, o, c))
        C.append(c)
        V.append(max(v, 0.0))
    if len(dates) < 2:
        return None
    return dates, np.array(O), np.array(H), np.array(L), np.array(C), np.array(V)


def parse_tx(arr):
    dates, O, H, L, C, V = [], [], [], [], [], []
    for a in arr:
        if not a or len(a) < 6:
            continue
        try:
            d = str(a[0])[:10]
            o, c, h, l, v = float(a[1]), float(a[2]), float(a[3]), float(a[4]), float(a[5])
        except Exception:
            continue
        if not (c > 0) or not math.isfinite(c):
            continue
        dates.append(d)
        O.append(o)
        H.append(max(h, o, c))
        L.append(min(l, o, c))
        C.append(c)
        V.append(max(v, 0.0))
    if len(dates) < 2:
        return None
    return dates, np.array(O), np.array(H), np.array(L), np.array(C), np.array(V)


# ----------------------------------------------------------------------------
# Indicators & features (mirrors src/app.js)
# ----------------------------------------------------------------------------
def rolling_mean(a, n):
    out = np.full(len(a), np.nan)
    if len(a) < n:
        return out
    cs = np.cumsum(np.insert(a.astype(float), 0, 0.0))
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def rolling_std(a, n):
    out = np.full(len(a), np.nan)
    for i in range(n - 1, len(a)):
        w = a[i - n + 1:i + 1]
        w = w[np.isfinite(w)]
        if len(w) == n:
            out[i] = float(np.std(w, ddof=1))
    return out


def ema_arr(a, n):
    out = np.empty(len(a))
    k = 2.0 / (n + 1)
    prev = a[0]
    for i in range(len(a)):
        prev = a[i] if i == 0 else a[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi_arr(c, n=14):
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    d = np.diff(c)
    gain = float(np.clip(d[:n], 0, None).sum())
    loss = float(np.clip(-d[:n], 0, None).sum())
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n, len(d)):
        g = max(d[i], 0.0)
        l = max(-d[i], 0.0)
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + l) / n
        out[i + 1] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def build_features(dates, O, H, L, C, V):
    n = len(C)
    ret1 = np.full(n, np.nan)
    ret1[1:] = C[1:] / C[:-1] - 1
    sma20 = rolling_mean(C, 20)
    sma60 = rolling_mean(C, 60)
    e12, e26 = ema_arr(C, 12), ema_arr(C, 26)
    macd = e12 - e26
    sig = ema_arr(macd, 9)
    macd_hist = macd - sig
    rsi14 = rsi_arr(C, 14)
    atr14 = np.full(n, np.nan)
    tr = np.empty(n)
    tr[0] = H[0] - L[0]
    tr[1:] = np.maximum(H[1:] - L[1:], np.maximum(np.abs(H[1:] - C[:-1]), np.abs(L[1:] - C[:-1])))
    cs = np.cumsum(np.insert(tr, 0, 0.0))
    atr14[13:] = (cs[14:] - cs[:-14]) / 14.0
    vol20 = rolling_std(ret1, 20)
    # rolling max close 60
    max60 = np.full(n, np.nan)
    for i in range(59, n):
        max60[i] = C[i - 59:i + 1].max()
    vmean = rolling_mean(V, 20)
    vstd = rolling_std(V, 20)
    volz = np.where((vstd > 0) & np.isfinite(vmean) & np.isfinite(vstd), (V - vmean) / np.where(vstd > 0, vstd, 1), np.nan)
    ret5 = np.full(n, np.nan); ret5[5:] = C[5:] / C[:-5] - 1
    ret20 = np.full(n, np.nan); ret20[20:] = C[20:] / C[:-20] - 1
    dd60 = np.where(max60 > 0, C / np.where(max60 > 0, max60, 1) - 1, np.nan)
    rng = np.where(C > 0, (H - L) / np.where(C > 0, C, 1), np.nan)
    feats = np.column_stack([
        ret1, ret5, ret20,
        (rsi14 - 50) / 50,
        macd_hist / C,
        C / sma20 - 1,
        C / sma60 - 1,
        vol20,
        volz,
        atr14 / C,
        dd60,
        rng,
    ])
    for i in range(60):
        feats[i, :] = np.nan
    return {
        'F': feats, 'ret1': ret1, 'ret20': ret20, 'sma20': sma20, 'sma60': sma60,
        'vol20': vol20, 'dd60': dd60,
    }


def dataset(dates, O, C, F, horizon, hurdle):
    X, y, meta = [], [], []
    n = len(C)
    for i in range(60, n - horizon - 1):
        f = F[i]
        if not np.all(np.isfinite(f)):
            continue
        entry = O[i + 1]
        exit_ = O[i + 1 + horizon]
        if not (entry > 0 and exit_ > 0):
            continue
        gross = exit_ / entry - 1
        net = gross - hurdle
        X.append(f)
        y.append(1 if net > 0 else 0)
        meta.append((dates[i], gross))
    return np.array(X, dtype=float), np.array(y, dtype=int), meta


# ----------------------------------------------------------------------------
# Logistic regression + walk-forward AUC
# ----------------------------------------------------------------------------
def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def fit_logistic(X, y, epochs=180, lr=0.08, l2=0.06):
    mu = X.mean(axis=0)
    sd = X.std(axis=0, ddof=1)
    sd[sd < 1e-12] = 1e-8
    Z = np.clip((X - mu) / sd, -5, 5)
    d = Z.shape[1]
    w = np.zeros(d)
    pos = int(y.sum())
    neg = len(y) - pos
    if pos == 0 or neg == 0:
        return {'const': True, 'b': 20.0 if pos else -20.0, 'w': w, 'mu': mu, 'sd': sd}
    b = math.log(pos / neg)
    for _ in range(epochs):
        p = sigmoid(Z @ w + b)
        err = (p - y) / len(y)
        gw = Z.T @ err + l2 * w
        gb = float(err.sum())
        w -= lr * gw
        b -= lr * gb
    return {'const': False, 'w': w, 'b': b, 'mu': mu, 'sd': sd}


def predict(model, x):
    if model.get('const'):
        return float(sigmoid(model['b']))
    z = np.clip((x - model['mu']) / model['sd'], -5, 5) @ model['w'] + model['b']
    return float(sigmoid(z))


def auc_score(y, s):
    y = np.asarray(y)
    s = np.asarray(s, dtype=float)
    pos = y == 1
    npos = int(pos.sum())
    nneg = len(y) - npos
    if npos == 0 or nneg == 0:
        return None
    order = np.argsort(s, kind='mergesort')
    sr = s[order]
    ranks = np.empty(len(s))
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and sr[j + 1] == sr[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return float((ranks[pos].sum() - npos * (npos + 1) / 2.0) / (npos * nneg))


def walk_forward_auc(X, y, horizon, min_train=180, max_window=620, epochs=140):
    step = max(12, horizon * 2)
    n = len(y)
    preds, acts = [], []
    start = min_train
    while start < n:
        train_end = start - horizon - 1
        if train_end >= max(40, min_train // 2):
            ts = max(0, train_end - max_window)
            m = fit_logistic(X[ts:train_end], y[ts:train_end], epochs=epochs)
            end = min(start + step, n)
            for i in range(start, end):
                preds.append(predict(m, X[i]))
                acts.append(int(y[i]))
        start += step
    if len(preds) < 12:
        return None, len(preds)
    return auc_score(acts, preds), len(preds)


# ----------------------------------------------------------------------------
# Multi-timeframe trend & relative strength
# ----------------------------------------------------------------------------
def trend_from_closes(closes, fast, slow):
    if len(closes) < slow + 2:
        return 0
    c = np.asarray(closes, dtype=float)
    f = rolling_mean(c, fast)
    s = rolling_mean(c, slow)
    i = len(c) - 1
    if not np.isfinite(f[i]) or not np.isfinite(s[i]) or not np.isfinite(f[i - 2]):
        return 0
    slope = f[i] / f[i - 2] - 1
    if c[i] > f[i] > s[i] and slope > 0:
        return 1
    if c[i] < f[i] < s[i] and slope < 0:
        return -1
    return 0


def resample_closes(dates, closes, mode):
    out, key = [], None
    for d, c in zip(dates, closes):
        if mode == 'month':
            k = d[:7]
        else:
            try:
                dt = datetime.strptime(d, '%Y-%m-%d')
                iso = dt.isocalendar()
                k = f'{iso[0]}-W{iso[1]:02d}'
            except Exception:
                k = d[:7]
        if k != key:
            out.append(float(c))
            key = k
        else:
            out[-1] = float(c)
    return out


def compute_trends(dates, C, F, ind):
    n = len(C)
    c = C[-1]
    s20, s60 = ind['sma20'][-1], ind['sma60'][-1]
    slope = (s20 / ind['sma20'][-6] - 1) if (np.isfinite(s20) and n >= 6 and np.isfinite(ind['sma20'][-6])) else 0.0
    if np.isfinite(s20) and np.isfinite(s60) and c > s20 > s60 and slope > 0:
        daily = 1
    elif np.isfinite(s20) and np.isfinite(s60) and c < s20 < s60 and slope < 0:
        daily = -1
    else:
        daily = 0
    weekly = trend_from_closes(resample_closes(dates, C, 'week'), 5, 10)
    monthly = trend_from_closes(resample_closes(dates, C, 'month'), 3, 6)
    return daily, weekly, monthly


def rs_vs_bench(dates, C, bench, n):
    if bench is None or len(C) <= n:
        return None
    bd, bc = bench
    bmap = {d: i for i, d in enumerate(bd)}
    # find last stock date present in bench
    bi = None
    for k in range(len(dates) - 1, max(-1, len(dates) - 8), -1):
        if dates[k] in bmap:
            bi = bmap[dates[k]]
            si = k
            break
    if bi is None or bi < n or si < n:
        return None
    sret = C[si] / C[si - n] - 1
    bret = bc[bi] / bc[bi - n] - 1
    return float(sret - bret)


# ----------------------------------------------------------------------------
# Per-stock analysis
# ----------------------------------------------------------------------------
def analyze_one(code, bench, horizon, hurdle, min_train=180):
    data = fetch_kline(code)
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
    # composite trend score 0-100
    trend_pts = (trend_d + trend_w + trend_m + 3) / 6.0
    if p_up is not None:
        prob_pts = min(1.0, max(0.0, (p_up - 0.42) / 0.2))
    else:
        prob_pts = 0.5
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
    return code, out


def load_benchmark():
    for fetcher in (
        lambda: http_json('https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000300&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61&klt=101&fqt=1&beg=20220101&end=20500101&lmt=1000000', timeout=15, retries=2),
    ):
        try:
            j = fetcher()
            kl = (j.get('data') or {}).get('klines') or []
            if len(kl) >= 100:
                d = [x.split(',')[0][:10] for x in kl]
                c = np.array([float(x.split(',')[2]) for x in kl])
                return d, c
        except Exception:
            pass
    for host in ('https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get',
                 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'):
        try:
            j = http_json(f'{host}?param=sh000300,day,,,641,qfq', timeout=15, retries=1)
            d0 = (j.get('data') or {}).get('sh000300') or {}
            arr = d0.get('qfqday') or d0.get('day') or []
            if len(arr) >= 100:
                return [str(a[0])[:10] for a in arr], np.array([float(a[2]) for a in arr])
        except Exception:
            continue
    try:
        url = ('https://quotes.sina.cn/cn/api/openapi.php/CN_MarketDataService.getKLineData'
               '?symbol=sh000300&scale=240&ma=no&datalen=800')
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://finance.sina.com.cn/'})
        with urllib.request.urlopen(req, timeout=12, context=_get_ssl_ctx()) as r:
            j = json.loads(r.read().decode('utf-8', errors='replace'))
        arr = (j.get('result') or {}).get('data') or []
        if len(arr) >= 100:
            return [str(x['day'])[:10] for x in arr], np.array([float(x['close']) for x in arr])
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0, help='only scan first N stocks (0 = all)')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--horizon', type=int, default=5)
    ap.add_argument('--cost', type=float, default=0.0008, help='one-way cost; hurdle = 2 * cost')
    ap.add_argument('--out', default=os.path.join(DATA_DIR, 'screener.json'))
    ap.add_argument('--universe', default=os.path.join(DATA_DIR, 'universe.json'))
    ap.add_argument('--universe-only', action='store_true')
    ap.add_argument('--no-universe', action='store_true')
    ap.add_argument('--resume', action='store_true', help='keep existing results in --out and only scan missing codes')
    args = ap.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    if not args.no_universe or not os.path.exists(args.universe):
        build_universe_file()
    if args.universe_only:
        return
    with open(args.universe, encoding='utf-8') as f:
        uni = json.load(f)
    stocks = uni.get('stocks') or []
    all_codes = [s[1] for s in stocks if len(s) >= 3]
    codes = list(all_codes)
    existing = {}
    if args.resume and os.path.exists(args.out):
        try:
            with open(args.out, encoding='utf-8') as f:
                existing = json.load(f).get('stocks') or {}
        except Exception:
            existing = {}
    if existing:
        todo = [c for c in codes if c not in existing]
        log(f'resume: {len(existing)} existing results, {len(todo)} remaining')
        codes = todo
    if args.limit and args.limit > 0:
        codes = codes[:args.limit]
    log(f'scanning {len(codes)} stocks · horizon={args.horizon} · hurdle={2 * args.cost:.4f} · workers={args.workers}')

    bench = load_benchmark()
    if bench is None:
        log('WARN: benchmark (CSI 300) unavailable; relative strength will be null')
    hurdle = 2.0 * args.cost
    results, failed = dict(existing), 0
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(analyze_one, c, bench, args.horizon, hurdle): c for c in codes}
        for fut in as_completed(futs):
            code = futs[fut]
            done += 1
            try:
                r = fut.result()
                if r is not None:
                    results[r[0]] = r[1]
                else:
                    failed += 1
            except Exception:
                failed += 1
            if done % 200 == 0 or done == len(codes):
                log(f'  {done}/{len(codes)} done · ok={len(results)} failed={failed} · {time.time() - t0:.0f}s')
                # Checkpoint every 400 stocks so an interrupted run can be resumed with --resume.
                if done % 400 == 0 or done == len(codes):
                    try:
                        write_payload(args.out, results, all_codes, args, hurdle)
                    except Exception as we:
                        log(f'  warn: checkpoint write failed: {we}')

    payload = write_payload(args.out, results, all_codes, args, hurdle)
    log(f'wrote {args.out}: covered={payload["covered"]}/{len(all_codes)} '
        f'(this run scanned {len(codes)}) failed={failed} tradeDate={payload["tradeDate"]} '
        f'aucMedian={payload["aucMedian"]} in {time.time() - t0:.0f}s')


def write_payload(path, results, all_codes, args, hurdle):
    aucs = [v['auc'] for v in results.values() if v.get('auc') is not None]
    auc_med = round(float(np.median(aucs)), 4) if aucs else None
    latest_dates = [v['date'] for v in results.values() if v.get('date')]
    trade_date = max(latest_dates) if latest_dates else None
    top = sorted(((k, v) for k, v in results.items() if v.get('up') is not None and v.get('auc') is not None),
                 key=lambda kv: (-kv[1]['score'], -kv[1]['auc']))[:30]
    payload = {
        'generatedAt': datetime.now(CST).strftime('%Y-%m-%d %H:%M:%S'),
        'tradeDate': trade_date,
        'horizon': args.horizon,
        'hurdle': round(hurdle, 5),
        'universe': len(all_codes),
        'covered': len(results),
        'aucMedian': auc_med,
        'top': [k for k, _ in top],
        'stocks': results,
    }
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)
    return payload


if __name__ == '__main__':
    main()
