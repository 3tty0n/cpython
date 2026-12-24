import sys

import rpycpython
from test.libregrtest.main import main

if __name__ == '__main__':
    rpycpython.set_param('threshold=30,function_threshold=40,trace_eagerness=5')
    rpycpython.enable(True)
    sys.argv[1:1] = ['--huntrleaks', '3:3']
    main()
