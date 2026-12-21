"""One-time migration requested by the owner: SSD filesystem root replaces SDD folder."""
import fcntl,json
from datetime import datetime
from zoneinfo import ZoneInfo
from checks import storage_check
from run import ROOT,atomic,load
with (ROOT/'state/daily-check.lock').open('a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 config=load(ROOT/'config.json',{});baseline=load(ROOT/'state/baseline.json',{})
 result,candidate=storage_check(config,baseline.get('storage'))
 now=datetime.now(ZoneInfo(config['timezone']));atomic(ROOT/'logs'/f'storage-root-correction-{now:%Y%m%d}.json',{'result':result,'storage':candidate})
 print('\n'.join(result['lines']))
 if result['errors']:raise SystemExit(str(result['errors']))
 atomic(ROOT/'state/storage-baseline-before-root-migration.json',baseline.get('storage',{}))
 baseline['storage']=candidate;atomic(ROOT/'state/baseline.json',baseline)
 print('Root SSD baseline updated; historical sent report retained.')
