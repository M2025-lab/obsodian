#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""北京独立日历 · 端到端实测台"""
import urllib.request, urllib.error, json, datetime

BASE = 'http://scm-workbench.pandi.ttb.test.ke.com'
M = {'HOLIDAY': 1 << 1, 'ADJUST': 1 << 2, 'WEEKEND': 1 << 3,
     'NEW_YEAR': 1 << 4, 'LEGAL_NEW_YEAR': 1 << 5, 'NEW_YEAR_EVE': 1 << 6,
     'QING_MING': 1 << 7, 'LABOR': 1 << 8, 'DRAGON': 1 << 9, 'MID_AUTUMN': 1 << 10,
     'NATIONAL_DAY': 1 << 11, 'HIGH_EXAM': 1 << 12, 'COLLEGE_EXAM': 1 << 13}

CAL_DAY = M['NEW_YEAR'] + M['LEGAL_NEW_YEAR']
NAT = sum(M[k] for k in ['HOLIDAY','WEEKEND','NEW_YEAR','LEGAL_NEW_YEAR','NEW_YEAR_EVE',
                         'QING_MING','LABOR','DRAGON','MID_AUTUMN','NATIONAL_DAY',
                         'HIGH_EXAM','COLLEGE_EXAM'])
NAT_SPECIAL = M['NEW_YEAR'] + M['NATIONAL_DAY'] + M['HIGH_EXAM'] + M['COLLEGE_EXAM']
BJ_A = M['NEW_YEAR'] + M['NATIONAL_DAY']
BJ_B = sum(M[k] for k in ['HOLIDAY','NEW_YEAR','LEGAL_NEW_YEAR','NEW_YEAR_EVE',
                          'QING_MING','LABOR','DRAGON','MID_AUTUMN','NATIONAL_DAY'])
BJ_C = BJ_B + M['WEEKEND']

GROUP_A = ['下单','接单','送达','复尺','报价变更','预埋件安装','派工','提交自检','实地验收','备货']
GROUP_B = ['入仓','通知送货','约工']
GROUP_C = ['通知复尺']

def bj_mask(name):
    if name in GROUP_A: return BJ_A
    if name in GROUP_B: return BJ_B
    if name in GROUP_C: return BJ_C
    return NAT

def nat_mask(name):
    return NAT_SPECIAL if name == '备货' else NAT

CAL = {}

def load_cal():
    req = urllib.request.Request(BASE + '/api/holidayCache/get', method='POST',
                                 headers={'Content-Type': 'application/json'})
    d = json.loads(urllib.request.urlopen(req, timeout=60).read().decode())
    for k, v in json.loads(d['data']).items():
        CAL[datetime.date.fromisoformat(k)] = v
    return len(CAL)

def skip(day, mask):
    return (CAL.get(day, 0) & mask) > 0

def fig(start, interval, mask):
    cur = start
    n = interval
    if n == 0 and skip(cur, mask):
        n = 1
    if n > 0:
        while n > 0:
            cur += datetime.timedelta(days=1)
            if skip(cur, mask): continue
            n -= 1
    elif n < 0:
        while n < 0:
            cur -= datetime.timedelta(days=1)
            if skip(cur, mask): continue
            n += 1
    return cur

def api(path, method='GET', body=None, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        return e.code, {'_body': e.read().decode('utf-8', 'replace')[:300]}

if __name__ == '__main__':
    n = load_cal()
    print('calendar days:', n)
    print('masks NAT=%d NATSPECIAL=%d A=%d B=%d C=%d CALDAY=%d' % (NAT, NAT_SPECIAL, BJ_A, BJ_B, BJ_C, CAL_DAY))
    for d in ['2026-05-29','2026-05-30','2026-05-31','2026-06-01','2026-06-05','2026-06-07','2026-06-10']:
        day = datetime.date.fromisoformat(d)
        print(d, day.strftime('%a'), 'bit=', CAL.get(day))
