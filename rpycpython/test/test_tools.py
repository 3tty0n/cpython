import sys
import tracemalloc
import unittest

import rpycpython

try:
    import _testinternalcapi as internals
except ImportError:
    internals = None

PROGRAM = '''
def leaf(i, act):
    act()
    return i + 1

def middle(i, act):
    r = leaf(i, act)
    r += 1
    return r

def items(n):
    for i in range(n):
        yield i

class Box:
    def __init__(self, v):
        self.v = v

def fail(i):
    raise ValueError(i)

def after(i):
    b = Box(i)
    try:
        fail(b.v)
    except ValueError:
        pass
    return sum(items(3)) + len(str(i))

def outer(act):
    s = 0
    for i in range(LAST + 4):
        s += middle(i, act)
        if i > LAST:
            s += after(i)
    return s
'''
E = sys.monitoring.events
EVENTS = ['PY_START', 'PY_RESUME', 'PY_RETURN', 'PY_YIELD', 'PY_UNWIND', 'CALL', 'C_RETURN', 'C_RAISE', 'LINE', 'RAISE',
          'EXCEPTION_HANDLED', 'JUMP', 'BRANCH_LEFT', 'BRANCH_RIGHT']


def make(last):
    scope = {'LAST': last}
    exec(compile(PROGRAM, 'program', 'exec'), scope)
    return scope


def once(last, act):
    for i in range(last):
        yield
    act()
    while True:
        yield


def chain(frame):
    names = []
    while frame is not None and frame.f_code.co_filename == 'program':
        names.append((frame.f_code.co_name, frame.f_lineno, sorted(frame.f_locals)))
        frame = frame.f_back
    return names


class ToolsTest(unittest.TestCase):
    maxDiff = None

    def compare(self, scenario):
        logs = []
        for guest in True, False, True:
            rpycpython.enable(guest)
            try:
                logs.append(scenario(5000))
            finally:
                sys.settrace(None)
                sys.setprofile(None)
                rpycpython.enable(True)
        self.assertGreater(len(logs[0]), 5)
        self.assertEqual(logs[0], logs[1])
        self.assertEqual(logs[2], logs[1])

    def monitor(self, codes_of=None, during=lambda: None):
        def scenario(last):
            scope, log = make(last), []
            tool = 3
            sys.monitoring.use_tool_id(tool, 'test')

            def install():
                for name in EVENTS:
                    def callback(code, *args, name=name):
                        if code.co_filename == 'program':
                            log.append((name, code.co_name, [a for a in args if isinstance(a, int)], chain(sys._getframe(1))))
                    sys.monitoring.register_callback(tool, getattr(E, name), callback)
                events = 0
                for name in EVENTS:
                    if codes_of is None or not name.startswith(('C_R', 'RAISE', 'EXC', 'PY_UNW')):
                        events |= getattr(E, name)
                if codes_of is None:
                    sys.monitoring.set_events(tool, events)
                else:
                    for name in codes_of:
                        sys.monitoring.set_local_events(tool, scope[name].__code__, events & ~(E.C_RETURN | E.C_RAISE))
                during()
            try:
                log.append(scope['outer'](once(last, install).__next__))
            finally:
                for name in EVENTS:
                    sys.monitoring.register_callback(tool, getattr(E, name), None)
                sys.monitoring.free_tool_id(tool)
            return log
        return scenario

    def test_global_events_from_an_inlined_frame(self):
        self.compare(self.monitor())

    def test_local_events_of_the_inner_frame(self):
        self.compare(self.monitor(['leaf']))

    def test_local_events_of_an_outer_frame(self):
        self.compare(self.monitor(['middle']))

    def test_local_events_of_the_loop(self):
        self.compare(self.monitor(['outer']))

    def hooked(self, install):
        def scenario(last):
            scope, log = make(last), []

            def tool(frame, event, arg):
                if frame.f_code.co_filename == 'program':
                    log.append((event, chain(frame), getattr(arg, '__name__', None)))
                return tool
            log.append(scope['outer'](once(last, lambda: install(tool)).__next__))
            install(None)
            return log
        return scenario

    def test_profile(self):
        self.compare(self.hooked(sys.setprofile))

    def test_trace(self):
        self.compare(self.hooked(sys.settrace))

    def test_frames_and_locals_that_a_call_sees(self):
        def scenario(last):
            log = []

            def look():
                log.extend(chain(sys._getframe(2)) * 3)
                sys._getframe(2).f_back.f_locals['i'] = 7
            log.append(make(last)['outer'](once(last, look).__next__))
            return log
        self.compare(scenario)

    def test_tool_leaves_inside_the_loop(self):
        def scenario(last):
            scope, log = make(last), []

            def tool(frame, event, arg):
                if frame.f_code.co_filename == 'program':
                    log.append((event, frame.f_code.co_name))
                    if len(log) == 20:
                        sys.setprofile(None)
            log.append(scope['outer'](once(last, lambda: sys.setprofile(tool)).__next__))
            return log
        self.compare(scenario)

    def test_the_guest_comes_back(self):
        def frames():
            scope = make(10)
            before = rpycpython.stats()['guest_frames']
            for _ in range(100):
                scope['outer'](lambda: None)
            return rpycpython.stats()['guest_frames'] - before
        rpycpython.enable(True)
        self.assertGreater(frames(), 90)
        for install in sys.setprofile, sys.settrace:
            install(lambda *args: None)
            watched = frames()
            install(None)
            self.assertLess(watched, 5)
            self.assertGreater(frames(), 90)

    def test_calls_are_inlined_again(self):
        sys.setprofile(lambda *args: None)
        sys.setprofile(None)
        scope = make(20000)
        for _ in range(3):
            before = rpycpython.stats()['guest_frames']
            scope['outer'](iter(range(10 ** 6)).__next__)
        self.assertLess(rpycpython.stats()['guest_frames'] - before, 2000)

    def test_memory_of_the_guest_is_not_traced(self):
        def first_call(on):
            scope = {}
            exec('def fresh(): pass', scope)
            fresh, traced = scope['fresh'], tracemalloc.get_traced_memory
            rpycpython.enable(on)
            tracemalloc.start()
            traced()
            before = traced()[0]
            fresh()
            after = traced()[0]
            tracemalloc.stop()
            return after - before
        self.assertEqual(first_call(True), first_call(False))
        rpycpython.enable(True)

    def test_the_guest_is_off(self):
        rpycpython.enable(False)
        try:
            sys.setprofile(lambda *args: None)
            sys.setprofile(None)
            before = rpycpython.stats()['guest_frames']
            make(10)['outer'](lambda: None)
            self.assertEqual(rpycpython.stats()['guest_frames'], before)
        finally:
            rpycpython.enable(True)


CALLS = ['f(i)', 'f(i, b=2)', 'f(*(i,))', 'box.item', 'box[i]', 'box[i] = i', 'Box(i)', 'box.get(i)', 'for x in g(i): pass', 'next(g(i))',
         'sum(x for x in (i,))', 'list(g(i))', 'max(g(i), key=f)']
INSTALLED = '''
class Box:
    def __init__(self, v=1): self.v = v
    @property
    def item(self): return self.v
    def __getitem__(self, i): return i
    def __setitem__(self, i, v): self.v = v
    def get(self, i): return i
def f(a, b=1): return a
def g(a): yield a
box = Box()
def loop(n, start, stop):
    for i in range(n):
        if i == n - 20: start()
        %s
    stop()
'''


@unittest.skipUnless(internals, 'needs _testinternalcapi')
class EvaluatorTest(unittest.TestCase):
    def test_every_call_notices_an_evaluator_that_is_installed_in_a_trace(self):
        for call in CALLS:
            found = []
            for guest in False, True:
                rpycpython.enable(guest)
                scope, names = {}, []
                exec(INSTALLED % call, scope)
                scope['loop'](5000, lambda: internals.set_eval_frame_record(names), internals.set_eval_frame_default)
                found.append(names)
            self.assertEqual(found[1], found[0], call)
            self.assertGreaterEqual(len(found[0]), 20)
        rpycpython.enable(True)


if __name__ == '__main__':
    rpycpython.enable(True)
    unittest.main()
