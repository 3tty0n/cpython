import sys

import py
from rpython.config.config import BoolOption, ChoiceOption, OptionDescription, StrOption, to_optparse

sys.path.insert(0, str(py.path.local(__file__).dirpath().dirpath()))

take_options = True


def get_additional_config_options():
    return OptionDescription('guest', 'The guest', [
        StrOption('host', 'the python that is built upon', cmdline='--host'),
        StrOption('described', 'groups of instructions described in RPython: all, none, or names with commas', default='all',
                  cmdline='--described'),
        BoolOption('borrow', 'take a local variable without a count where the compiler of the host allows it', default=True,
                   cmdline='--borrow'),
        ChoiceOption('host_bodies', 'which bodies of the host run an instruction that is not described', ['general', 'specialised'],
                     default='specialised', cmdline='--host-bodies'),
        BoolOption('moved_arguments', 'let a body of the host move the arguments of a call into the new frame in place of copying them',
                   default=True, cmdline='--moved-arguments'),
        BoolOption('known_callbacks', 'the host changes the memory of the guest only through the callbacks', default=True,
                   cmdline='--known-callbacks'),
        BoolOption('one_trace', 'enter a function from compiled code as from C, so that it has one trace', default=True, cmdline='--one-trace'),
        BoolOption('threads', 'run compiled code in every thread, not only in the one that loads the library', default=True,
                   cmdline='--threads'),
        BoolOption('check', 'use the descriptions outside of traces too and report a declined one that changed something',
                   default=False, cmdline='--check'),
        BoolOption('count', 'count the instructions in the bodies of the host, and let a host with counters see the writes', default=False,
                   cmdline='--count')])


def parser(config):
    return to_optparse(config, useoptions=['guest.*'], parserkwargs={'usage': 'target.py [options]'})


def print_help(config):
    parser(config).print_help()


def target(driver, args):
    parser(driver.config).parse_args(args)
    from rpycpython.entry import entry_point
    return entry_point, None
