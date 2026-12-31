# -*- coding: utf-8 -*-
"""基于「项目经理发的原始消息」构建问题分类输入。

口径（用户明确）：
  - 云助理目前由人工回复，人工回复/处理结果对识别问题类型无关；
  - 只看项目经理发的消息（sender_type=2，含「被窝项目经理/被窝交付/被窝胡中华」等），
    识别这条消息想让云助理干什么；
  - 不关心后续是否办成：例如想发退货但被查证不能退，也只识别为「退货」，
    不要因为后续不能办而错分成「进度确认」。

用法：
  python3 build_classification_input.py --messages <xlsx> --issues <issues.json> --out <input.json>
"""
import argparse
import html
import json
import re
import zipfile

PM_SENDER_TYPE = '2'


def parse_xlsx(path):
    z = zipfile.ZipFile(path)
    sheet = z.read('xl/worksheets/sheet1.xml').decode('utf8')
    rows = []
    for rm in re.finditer(r'<row[^>]*>(.*?)</row>', sheet, re.S):
        cells = []
        for cm in re.finditer(r'<c\b[^>]*>(.*?)</c>', rm.group(1), re.S):
            body = cm.group(1)
            if '<is>' in body:
                val = ''.join(html.unescape(x) for x in re.findall(r'<t[^>]*>(.*?)</t>', body, re.S))
            else:
                vm = re.search(r'<v>(.*?)</v>', body, re.S)
                val = html.unescape(vm.group(1)) if vm else ''
            cells.append(val)
        rows.append(cells)
    return rows[0], rows[1:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--messages', required=True)
    ap.add_argument('--issues', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    header, rows = parse_xlsx(args.messages)
    h = {k: header.index(k) for k in header}
    msgmap = {}
    for r in rows:
        if len(r) > h['id'] and r[h['id']].isdigit():
            msgmap[r[h['id']]] = {
                'id': r[h['id']],
                'msg_time': r[h['msg_time']] if len(r) > h['msg_time'] else '',
                'sender_name': r[h['sender_name']] if len(r) > h['sender_name'] else '',
                'sender_type': r[h['sender_type']] if len(r) > h['sender_type'] else '',
                'text': r[h['text_content']] if len(r) > h['text_content'] else '',
            }

    issues = json.load(open(args.issues, encoding='utf-8'))['rows']
    result = []
    for r in issues:
        iid, gid, typ, qname, mcode, mname, owner, detail, itime, status, gmids = r[:11]
        pm_msgs = []
        for g in str(gmids or '').split(','):
            g = g.strip()
            if g and g in msgmap:
                m = msgmap[g]
                if m['sender_type'] == PM_SENDER_TYPE and m['text'].strip():
                    pm_msgs.append(dict(m))
        pm_msgs.sort(key=lambda x: x['msg_time'])
        result.append({
            'issue_id': iid,
            'current_type': typ,
            'current_type_name': qname,
            'current_material': mname,
            'owner': owner,
            'detail': detail,
            'issue_time': itime,
            'pm_messages': pm_msgs,
            'pm_text': '\n'.join(m['text'] for m in pm_msgs),
        })
    json.dump(result, open(args.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('issues', len(result), 'with PM msgs', sum(1 for x in result if x['pm_messages']))
    print('PM msgs total', sum(len(x['pm_messages']) for x in result))


if __name__ == '__main__':
    main()
