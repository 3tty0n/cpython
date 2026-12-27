import collections
import concurrent.futures
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import warnings
from test import support
from test.libregrtest.findtests import findtests

EAGER = 'threshold=30,function_threshold=40,trace_eagerness=5'
MODES = {'host': None, 'guest': '', 'eager': EAGER}


def full_name(name):
    return 'test.' + name.removeprefix('test.')


def run_module(mode, name):
    warnings.simplefilter('ignore')
    support.use_resources = {}
    if MODES[mode] is not None:
        import rpycpython
        if MODES[mode]:
            rpycpython.set_param(MODES[mode])
        rpycpython.enable(True)
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(full_name(name)))
    except unittest.SkipTest:
        suite = unittest.TestSuite()
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    failed = sorted({re.sub('0x[0-9a-f]+', '', case.id()) for case, _ in result.failures + result.errors})
    stats = rpycpython.stats() if MODES[mode] is not None else {}
    sys.__stdout__.write('\n' + json.dumps([result.testsRun, failed, stats]) + '\n')
    sys.__stdout__.flush()
    os._exit(0)


def run_child(mode, name):
    command = [sys.executable, '-W', 'ignore', os.path.abspath(__file__), '--run', mode, name]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
        try:
            child = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, cwd=place, timeout=1200)
        except subprocess.TimeoutExpired:
            return None, 'timeout'
    lines = [line for line in child.stdout.splitlines() if line.startswith(b'[')]
    result = json.loads(lines[-1]) if child.returncode == 0 and lines else None
    return result, '\n'.join(['exit %d' % child.returncode] + child.stderr.decode(errors='replace').splitlines()[-5:])


def compare(name, modes):
    return name, [run_child(mode, name) for mode in modes]


def main(jobs, modes, names):
    names = names or findtests()
    missing = [name for name in names if importlib.util.find_spec(full_name(name)) is None]
    if missing:
        sys.exit('error: no such module: ' + ' '.join(missing))
    modes = ['host'] + modes.split(',')
    total = collections.Counter()
    crashed = 0
    with concurrent.futures.ThreadPoolExecutor(int(jobs)) as pool:
        for name, results in pool.map(lambda name: compare(name, modes), names):
            host, said = results[0]
            if host is None:
                print(name, 'host', said)
            for mode, (result, _) in zip(modes[1:], results[1:]):
                if result is None or host is None:
                    crashed += 1
                    print(name, mode, 'crashed' if host else 'crashed in the host too')
                    continue
                ran, failed, stats = result
                total.update(stats)
                total.update({mode + ' tests': ran, mode + ' failures': len(set(failed) - set(host[1]))})
                new = sorted(set(failed) - set(host[1]))
                print(name, mode, 'tests', ran, 'of', host[0], 'violations', stats.get('violations', 0), 'only in the guest', len(new), *new, flush=True)
    counts = {name: count for name, count in total.items() if name.isupper()}
    print({name: count for name, count in total.items() if name not in counts}, 'crashed', crashed)
    if counts:
        print('instructions in the guest', sum(counts.values()), 'kinds', len(counts))


if __name__ == '__main__':
    if sys.argv[1] == '--run':
        run_module(*sys.argv[2:])
    else:
        main(sys.argv[1], sys.argv[2], sys.argv[3:])
