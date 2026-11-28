"""Fresh-process import latency, CPU and peak RSS; excludes live network/GUI."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PROBE = '''import time, resource, json, sys
wall = time.perf_counter(); cpu = time.process_time()
import web.app
import scheduler
print(json.dumps({"wall_ms": (time.perf_counter()-wall)*1000,
"cpu_ms": (time.process_time()-cpu)*1000,
"rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)}))
'''
if __name__ == '__main__':
    rows = [json.loads(subprocess.check_output([sys.executable, '-c', PROBE], cwd=ROOT, env=os.environ)) for _ in range(5)]
    print(json.dumps({'samples': rows, 'median': {key: statistics.median(r[key] for r in rows) for key in rows[0]}}, indent=2))
