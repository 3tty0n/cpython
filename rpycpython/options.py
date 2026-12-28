from rpython.config.translationoption import get_translation_config

GROUPS = ['variable_access', 'control_flow', 'primitive_operations', 'iteration_protocol', 'name_resolution', 'member_lookup',
          'function_calls', 'data_structures', 'builtin_functions', 'argument_binding', 'implicit_calls', 'generators',
          'c_functions', 'c_subscripts', 'c_numbers', 'c_types', 'c_iterators']

options = get_translation_config().guest
if options.host is None:
    raise ValueError('--host=PATH is missing')
described = {'all': GROUPS, 'none': []}.get(options.described, options.described.split(','))
unknown = [name for name in described if name not in GROUPS]
if unknown:
    raise ValueError('--described: no group %s; the groups are %s' % (unknown, GROUPS))
if 'variable_access' not in described and not options.borrow:
    raise ValueError('--no-borrow changes only the description of variable_access')
if not described and options.check:
    raise ValueError('--check needs a described group')
