"""求解：给定频道类型(allowedRoomTypeId)，找出服务端会接受的建房组合；
优先选客户端隐藏(show=false)的地图，用来验证「正常人看不到但能建」的非常规房间。"""
import json
import xml.etree.ElementTree as ET

GD = r'D:\code\sjsf\_work\reverse\official\gamedata'
MAPXML = r'D:\code\sjsf\_work\reverse\official\config\map_6dfeb0360f26fba50a859e6cb4ba7c26.xml'


def load(n):
    with open(GD + '\\' + n, encoding='utf-8') as f:
        return json.load(f)


chrule = load('channelRule.json')
member = load('channel_roomMember.json')
roomrule = load('channel_roomRule.json')

# parse maps
maps = {}
root = ET.parse(MAPXML).getroot()
for child in root.findall('child'):
    try:
        mid = int((child.findtext('id') or '0').strip())
    except ValueError:
        continue
    name = (child.findtext('name') or '').strip()
    types = [t for t in (child.findtext('type') or '').split('|') if t.strip()]
    show = (child.findtext('show') or '').strip().lower()
    maps[mid] = {'id': mid, 'name': name, 'types': set(types), 'show': show}

# index member / rule by mode
mem_by_mode = {}
for k, v in member.items():
    mem_by_mode.setdefault(str(v.get('type')), []).append(v)
rule_by_mode = {}
for k, v in roomrule.items():
    rule_by_mode.setdefault(str(v.get('type')), []).append(v)


def rules_for(mode, ct):
    out = []
    for v in rule_by_mode.get(str(mode), []):
        for d in v.get('datas', []):
            cts = str(d.get('channelType', '')).split('|')
            if str(ct) in cts:
                nums = []
                rules = d.get('rules') or {}
                for r in rules.values():
                    nums.append(int(r.get('number')))
                out.append((d.get('ruleType'), sorted(set(nums)), d.get('name')))
    return out


def members_for(mode, ct):
    out = []
    for v in mem_by_mode.get(str(mode), []):
        for d in v.get('datas', []):
            cts = str(d.get('channelType', '')).split('|')
            if str(ct) in cts:
                out.append(([int(x) for x in str(d.get('member', '')).split('|') if x], d.get('base')))
    return out


def solve(ct, prefer_hidden=True):
    cr = chrule.get(str(ct))
    if not cr:
        return None
    allowed = [m for m in str(cr.get('mode', '')).split('|') if m]
    cands = []
    for mode in allowed:
        rl = rules_for(mode, ct)
        mm = members_for(mode, ct)
        if not rl or not mm:
            continue
        ms = [m for m in maps.values() if mode in m['types']]
        if not ms:
            continue
        hidden = [m for m in ms if m['show'] == 'false']
        pool = hidden if (prefer_hidden and hidden) else ms
        mp = sorted(pool, key=lambda x: x['id'])[0]
        for (rt, nums, rname) in rl:
            if not nums:
                continue
            cands.append({
                'channelType': ct, 'channelTypeName': cr.get('channelTypeName'),
                'raceType': int(mode), 'mapId': mp['id'], 'mapName': mp['name'],
                'mapHidden': mp['show'] == 'false',
                'ruleType': rt, 'ruleValue': nums, 'ruleName': rname,
                'members': mm[0][0], 'base': mm[0][1],
            })
    return cands


if __name__ == '__main__':
    for ct in (1, 220, 221, 222, 224, 205, 2, 999):
        cands = solve(ct)
        print(f'\n==== channelType {ct} ({chrule.get(str(ct),{}).get("channelTypeName")}) ====')
        if not cands:
            print('  no candidate')
            continue
        # 展示带隐藏地图的候选优先
        cands.sort(key=lambda c: (not c['mapHidden'], c['raceType']))
        for c in cands[:6]:
            print(f"  race={c['raceType']:>5} map={c['mapId']}({c['mapName']}){'[隐藏]' if c['mapHidden'] else ''} "
                  f"ruleType={c['ruleType']} ruleValue∈{c['ruleValue'][:8]} members={c['members']} base={c['base']}")
