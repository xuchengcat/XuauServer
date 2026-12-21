"""Read-only IM reward discovery. No posting, enrollment or link registration."""
import concurrent.futures, copy, hashlib, html, json, os, re, subprocess, tempfile, time
import urllib.request, urllib.parse
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = 'https://m.immotors.com/app/planet/api/'
SKILL = Path('/home/xuau/.codex/skills/im-community-posting')
EXCLUDED = re.compile(r'提车|首周体验|锁单')
REWARD = re.compile(r'水晶|奖励|奖品|好礼|津贴')

def request(path):
    req = urllib.request.Request(API + path, headers={'User-Agent': 'IM-reward-daily-readonly'})
    with urllib.request.urlopen(req, timeout=20) as response:
        value = json.load(response)
    if str(value.get('resultCode')) != '200' or not isinstance(value.get('data'), dict):
        raise RuntimeError('智己公开接口异常：' + path.split('?')[0])
    return value['data']

def inspiration():
    # Reuse the HA vault through the skill, with its shared refresh lock. Never copy tokens.
    topics = {}; cursor = None
    for page in range(5):
        with tempfile.TemporaryDirectory(prefix='im-rewards-') as temp:
            output = Path(temp) / 'result.json'
            cmd = ['sudo', '-n', str(SKILL / '.venv/bin/python'), str(SKILL / 'scripts/im_community.py'),
                   '--ha-config', '/mnt/SDD128G/homeassistant/config', 'query', 'inspiration',
                   '--count', '100', '--output', str(output)]
            if cursor: cmd += ['--last-item', cursor]
            done = subprocess.run(cmd, capture_output=True, timeout=70)
            if done.returncode: raise RuntimeError('智己灵感列表读取失败；未发送短信或更改登录方式')
            raw = subprocess.run(['sudo', '-n', 'cat', str(output)], capture_output=True, timeout=10, check=True)
            data = json.loads(raw.stdout)
        if not data.get('blocks'):
            if page: return list(topics.values()), ['灵感列表分页未返回数据；仅覆盖已取得的话题，不代表全平台无新活动。']
            raise RuntimeError('智己灵感列表为空，保留上次基线')
        for item in data['blocks']:
            topics[str(item['id'])] = {'id': str(item['id']), 'name': item.get('originTopicName') or item.get('topicName', '').strip('#')}
        if not data.get('hasMore'): return list(topics.values()), []
        following = str(data.get('next', ''))
        if not following or following == cursor: break
        cursor = following
    return list(topics.values()), ['灵感列表到达分页上限，覆盖范围可能不完整。']

def deadline_from(text, today):
    """Use activity prose dates, never extRewardEndTime (frequently not the real deadline)."""
    match = re.search(r'(?:至|到|[-—~～])\s*(?:(20\d{2})\s*[年/.-]\s*)?(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?', text)
    if not match: return None
    try: return date(int(match[1] or today.year), int(match[2]), int(match[3])).isoformat()
    except ValueError: return None

def ocr_article(article, cache, budget):
    content = article.get('content', '')
    digest = hashlib.sha256(content.encode()).hexdigest()
    path = cache / (digest + '.json')
    if path.exists(): return json.loads(path.read_text())
    plain = html.unescape(re.sub('<[^>]+>', '\n', content))
    urls = list(dict.fromkeys(html.unescape(u) for u in re.findall(r'<img[^>]+src=["\x27]([^"\x27]+)', content)))
    texts = []; complete = True
    for url in urls[:30]:
        if time.monotonic() >= budget: complete = False; break
        parsed = urllib.parse.urlparse(url)
        # Official article image URLs only; never arbitrary local/file/internal fetches.
        if parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.immotors.com'):
            complete = False; continue
        try:
            with urllib.request.urlopen(url, timeout=15) as response: image = response.read(25 * 1024 * 1024 + 1)
            if len(image) > 25 * 1024 * 1024: complete = False; continue
            with tempfile.NamedTemporaryFile(suffix='.img') as temp:
                temp.write(image); temp.flush()
                result = subprocess.run(['tesseract', temp.name, 'stdout', '-l', 'chi_sim+eng'],
                                        capture_output=True, text=True, env={**os.environ, 'OMP_THREAD_LIMIT': '1'}, timeout=min(25, max(1, budget-time.monotonic())))
            if result.returncode: complete = False
            else: texts.append(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError): complete = False
    if len(urls) > 30: complete = False
    result = {'hash': digest, 'text': plain + '\n' + '\n'.join(texts), 'complete': complete}
    if complete:
        cache.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False)); path.chmod(0o600)
    return result

def rule_excerpt(text):
    compact = re.sub(r'[ \t]+', '', text)
    lines = [line.strip() for line in compact.splitlines() if line.strip()]
    selected = []
    for i, line in enumerate(lines):
        if re.search(r'水晶|100字|6[图张]|30秒|每.*平台|7.?15|AI|登记|互.*享|首次', line, re.I):
            selected.extend(lines[max(0, i-1):min(len(lines), i+2)])
    return '\n'.join(dict.fromkeys(selected))[:5000]

def discover(topic, today, cache, budget):
    detail = request('v1/topic/detail?topicId=' + topic['id'])
    name = detail.get('topicName', topic['name']); desc = detail.get('topicDesc', '')
    if EXCLUDED.search(name): return None
    deadline = deadline_from(desc, today)
    if deadline and deadline < today.isoformat(): return None
    hottest = request('v1/topic/content/hottest?topicId=' + topic['id'] + '&count=20')
    official = [b for b in hottest.get('blocks', []) if str(b.get('resourceType')) == '260'
                and str(b.get('accountId')) == '44546221515210752']
    article_id = str(official[0]['id']) if official else None
    if not article_id:
        known_path = ROOT / 'state/im-rewards-known.json'
        known = json.loads(known_path.read_text()) if known_path.exists() else {}
        article_id = known.get(topic['id'], {}).get('article_id')
    rules = {'text': '', 'hash': '', 'complete': False}
    if article_id:
        article = request('v2/content/pgc?resourceId=' + article_id)
        rules = ocr_article(article, cache, budget)
    if not deadline: deadline = deadline_from(re.sub(r'\s+', '', rules['text']), today)
    if deadline and deadline < today.isoformat(): return None
    if not REWARD.search(desc + rules['text']): return None
    return {'id': topic['id'], 'name': name, 'description': desc, 'deadline': deadline,
            'article_id': article_id, 'url': 'https://m.immotors.com/app/community/' +
            (f'content?type=260&id={article_id}' if article_id else f'topic-sheet?id={topic["id"]}'),
            'rules_hash': rules['hash'], 'rules_complete': rules['complete'], 'rules_excerpt': rule_excerpt(rules['text'])}

def render(entries, previous, known, today):
    lines = []; active = {}
    for entry in entries:
        if not entry: continue
        # Curated verification is valid only for the exact article revision.
        verified = known.get(entry['id'], {})
        # User completion/preferences survive changes to the official rules.
        if verified.get('participation', {}).get('suppress_reminders'): continue
        if verified.get('rules_hash') != entry.get('rules_hash'): verified = {}
        deadline = verified.get('deadline') or entry.get('deadline')
        if deadline and deadline < today.isoformat(): continue
        participation = verified.get('participation', {})
        platforms = {k: v for k, v in verified.get('external', {}).items() if k not in participation.get('completed_platforms', [])}
        if participation.get('community_completed') and not platforms and verified: continue
        old = (previous or {}).get('topics', {}).get(entry['id'])
        current = {**entry, 'deadline': deadline}
        current['signature'] = hashlib.sha256(json.dumps({k: current.get(k) for k in
            ['name', 'description', 'deadline', 'article_id', 'rules_hash']}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        tag = '新增' if old is None else '规则有变化' if old.get('signature') != current['signature'] else '进行中'
        active[entry['id']] = current
        reward = '；'.join(f'{k} {v}水晶' for k, v in platforms.items())
        if verified.get('official_reuse_bonus') and not participation.get('community_completed'):
            reward += f'；官方引用另奖{verified["official_reuse_bonus"]}水晶'
        if not reward: reward = '奖励细则待人工核对（官方规则图已保存OCR摘录）'
        label = '已有社区帖，仅核对未完成的站外分享/登记' if participation.get('community_completed') else verified.get('requirements', '')
        lines.append(f'• 【{tag}】{entry["name"]}｜截止 {deadline or "待核实"}\n  {reward.lstrip("；")}')
        if label: lines.append('  ' + label)
        if not verified:
            lines.append('  官方简介：' + entry['description'][:250])
            excerpt = entry.get('rules_excerpt', '')
            if excerpt: lines.append('  规则图OCR线索（金额/资格须核对原图）：' + re.sub(r'\s+', ' ', excerpt)[:550])
        lines.append('  ' + entry['url'])
        if not entry.get('rules_complete'): lines.append('  官方图片规则未完整识别，不能视为已确认参与资格。')
    if not lines: lines.append('本次已查范围内，未确认仍可参加的奖励话题。')
    elif not any('【新增】' in x or '【规则有变化】' in x for x in lines): lines.insert(0, '本次未发现新增或规则变化，当前仍有效的活动如下：')
    lines += ['同一活动每平台限次及互斥规则以原文为准；未核实的站外登记不视为从未参加。',
              '范围：当前灵感列表、公开话题及官方活动图文；未完整覆盖达人独立任务。']
    return lines, active

def im_rewards_check(config, previous, now):
    options = config.get('im_rewards', {})
    if not options.get('enabled'): return {'lines': ['未启用'], 'errors': []}, previous or {}
    cache = ROOT / 'state/im-rewards-cache'; cache.mkdir(parents=True, exist_ok=True)
    known_path = ROOT / 'state/im-rewards-known.json'
    known = json.loads(known_path.read_text()) if known_path.exists() else {}
    topics, errors = inspiration(); entries = []; failed = []; budget = time.monotonic() + 420
    def fetch(topic): return discover(topic, now.date(), cache, budget)
    wanted = [t for t in topics if not EXCLUDED.search(t['name'])]
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fetch, topic): topic for topic in wanted}
        for future in concurrent.futures.as_completed(futures):
            topic = futures[future]
            try: entries.append(future.result())
            except Exception:
                errors.append('话题“' + topic['name'] + '”查询失败，保留该话题上次记录。'); failed.append(topic['id'])
    entries.sort(key=lambda e: ((e or {}).get('deadline') or '9999', (e or {}).get('name', '')))
    lines, active = render(entries, previous, known, now.date())
    # Preserve missing records on partial pagination/failures, so outages don't produce false "new" alerts.
    state = copy.deepcopy(previous or {}); state.setdefault('topics', {}).update(active)
    state['last_checked_at'] = now.isoformat()
    return {'lines': lines, 'errors': errors, 'topics': active}, state
