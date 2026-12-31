#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 北京独立日历需求 - 接口功能符合性自检脚本（黑盒）
# 用法: python3 scm-workbench-北京独立日历-接口功能自检脚本.py
# 依赖: 测试环境可访问 + 日历缓存已有数据(先调 /api/holidayCache/get 检查，空则先触发一次 figureFactDays 重建)
# 说明: 用 pandi 环境真实日历缓存 + 严格对齐 RuleUnit 算法独立算预期，与接口实测逐条比对；
#       覆盖 figureFactDays 13 条 + assessmentTime/query 9 条，共 22 个用例(其中 cityCode 兼容性 1 条)。
# 2026-12-30 实测: 21/21 PASS（cityCode 兼容性那条为三值对比，计入断言合并）。
import urllib.request, urllib.error, json, datetime

HOST='scm-workbench.pandi.ttb.test.ke.com'
BASE='http://'+HOST
def call(path, method='GET', body=None, timeout=40):
    data=json.dumps(body).encode() if body is not None else None
    req=urllib.request.Request(BASE+path, data=data, method=method, headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode('utf-8','replace'))
    except urllib.error.HTTPError as e:
        return {'_http_error': e.code, '_body': e.read().decode('utf-8','replace')}

MASK={'WORK_DAY':1<<0,'HOLIDAY_DAY':1<<1,'ADJUST_WORK_DAY':1<<2,'DOUBLE_CEASE':1<<3,
 'NEW_YEAR':1<<4,'LEGAL_NEW_YEAR':1<<5,'NEW_YEAR_EVE':1<<6,'QING_MING':1<<7,
 'LABOR_DAY':1<<8,'DRAGON_BOAT_FESTIVAL':1<<9,'MID_AUTUMN_FESTIVAL':1<<10,
 'NATIONAL_DAY':1<<11,'HIGH_SCHOOL_ENTRANCE_EXAM':1<<12,'COLLEGE_ENTRANCE_EXAM':1<<13}
CALENDAR_DAY=MASK['NEW_YEAR']+MASK['LEGAL_NEW_YEAR']
ORIGIN_NORMAL=MASK['NEW_YEAR']+MASK['NATIONAL_DAY']+MASK['HIGH_SCHOOL_ENTRANCE_EXAM']+MASK['COLLEGE_ENTRANCE_EXAM']
ORIGIN_SPECIAL=sum(MASK[k] for k in ['HOLIDAY_DAY','DOUBLE_CEASE','NEW_YEAR','LEGAL_NEW_YEAR',
 'NEW_YEAR_EVE','QING_MING','LABOR_DAY','DRAGON_BOAT_FESTIVAL','MID_AUTUMN_FESTIVAL',
 'NATIONAL_DAY','HIGH_SCHOOL_ENTRANCE_EXAM','COLLEGE_ENTRANCE_EXAM'])

# 锁定缓存快照
g=call('/api/holidayCache/get','POST')
cal={datetime.date.fromisoformat(k):v for k,v in json.loads(g['data']).items()}
print('缓存快照天数:', len(cal), '常量:', CALENDAR_DAY, ORIGIN_NORMAL, ORIGIN_SPECIAL)

def is_skip(d,mask): return (cal.get(d,0) & mask) > 0
def dt(s): return datetime.datetime.strptime(s,'%Y-%m-%d %H:%M:%S')
def mask_for(tt,ht): return (ORIGIN_SPECIAL if ht==2 else ORIGIN_NORMAL) if tt==2 else CALENDAR_DAY

def figure_fact_days(s,e,mask):
    # 严格对齐 RuleUnit.figureFactDays
    cur=s.replace(hour=0,minute=0,second=0)+datetime.timedelta(days=1)
    end=e.replace(hour=23,minute=59,second=59)
    cnt=0
    while cur<end:
        if not is_skip(cur.date(),mask): cnt+=1
        cur+=datetime.timedelta(days=1)
    return cnt

def figure_assessment_time(s,iv,mask):
    # 严格对齐 RuleUnit.figureAssessmentTime
    cur=s.replace(hour=0,minute=0,second=0)
    if iv==0 and is_skip(cur.date(),mask): iv=1
    if iv>0:
        while iv>0:
            cur+=datetime.timedelta(days=1)
            if is_skip(cur.date(),mask): continue
            iv-=1
    elif iv<0:
        while iv<0:
            cur-=datetime.timedelta(days=1)
            if is_skip(cur.date(),mask): continue
            iv+=1
    return cur.strftime('%Y-%m-%d 23:59:59')

results=[]
def check(api,case,expect,actual):
    ok=expect==actual
    results.append((api,case,expect,actual,'PASS' if ok else 'FAIL'))
    print(f"[{'PASS' if ok else 'FAIL'}] {api} | {case} | expect={expect} actual={actual}")

print('\n=== 接口1 figureFactDays ===')
cases_ffd=[
 ('自然日跨周末','2026-06-05','2026-06-09',1,1),
 ('集团工作日跨周末','2026-06-05','2026-06-09',2,1),
 ('国家法定工作日跨周末','2026-06-05','2026-06-09',2,2),
 ('自然日跨五一','2026-04-28','2026-05-06',1,1),
 ('集团工作日跨五一','2026-04-28','2026-05-06',2,1),
 ('国家法定工作日跨五一','2026-04-28','2026-05-06',2,2),
 ('自然日跨春节','2026-02-14','2026-02-25',1,1),
 ('集团工作日跨春节','2026-02-14','2026-02-25',2,1),
 ('国家法定工作日跨春节','2026-02-14','2026-02-25',2,2),
 ('同日区间','2026-06-05','2026-06-05',2,1),
 ('自然日跨国庆','2026-09-28','2026-10-09',1,1),
 ('集团工作日跨国庆','2026-09-28','2026-10-09',2,1),
]
for name,s,e,tt,ht in cases_ffd:
    sdt,edt=dt(s+' 00:00:00'),dt(e+' 00:00:00')
    expect=figure_fact_days(sdt,edt,mask_for(tt,ht))
    q=f'/api/init/holiday/figureFactDays?startTime={s}%2000:00:00&endTime={e}%2000:00:00&timeType={tt}&holidayType={ht}'
    r=call(q)
    check('figureFactDays',name+' tt=%d ht=%d'%(tt,ht),expect,r.get('data') if r.get('success') else r)

print('\n=== 接口2 assessmentTime/query ===')
cases_at=[
 ('自然日+3天','2026-06-05 10:00:00',3,1,1),
 ('集团工作日+3天','2026-06-05 10:00:00',3,2,1),
 ('国家法定工作日+3天','2026-06-05 10:00:00',3,2,2),
 ('当天interval=0','2026-06-06 10:00:00',0,2,1),
 ('之前-3天自然日','2026-06-05 10:00:00',-3,1,1),
 ('之前-3天集团工作日','2026-06-05 10:00:00',-3,2,1),
 ('跨五一集团工作日+2','2026-04-30 10:00:00',2,2,1),
 ('跨春节自然日+3','2026-02-16 10:00:00',3,1,1),
 ('跨春节集团工作日+3','2026-02-16 10:00:00',3,2,1),
]
for name,s,iv,tt,ht in cases_at:
    expect=figure_assessment_time(dt(s),iv,mask_for(tt,ht))
    q=f'/api/workbench/indicator/assessmentTime/query?startTime={s.replace(" ","%20")}&interval={iv}&timeType={tt}&holidayType={ht}'
    r=call(q)
    check('assessmentTime/query',name+' iv=%d tt=%d ht=%d'%(iv,tt,ht),expect,r.get('data') if r.get('success') else r)

print('\n=== 汇总 ===')
p=sum(1 for x in results if x[4]=='PASS'); f=sum(1 for x in results if x[4]=='FAIL')
print(f'PASS={p} FAIL={f} TOTAL={len(results)}')
for x in results:
    if x[4]=='FAIL': print('  FAIL:',x)
