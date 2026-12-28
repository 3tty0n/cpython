from rpython.rlib.hostlookups import LookupDomain
from rpython.rtyper.lltypesystem import lltype
from rpython.rtyper.tool import rffi_platform

from rpycpython.border import close, discard, discard_object, take
from rpycpython.codes import name_of
from rpycpython.described.control_flow import truth
from rpycpython.described.name_resolution import bindings, hash_of
from rpycpython.described.primitive_operations import EQUAL, NOT_EQUAL
from rpycpython.groups import DECLINED, group
from rpycpython.held import Ref
from rpycpython.host import functions, internals
from rpycpython.numbers import layout as objects, leaf, owned, retain_counted
from rpycpython.raw import fixed, load, load_int, store

describes = group('member_lookup')
OTHER, FIELD, SLOT, METHOD, ATTRIBUTE, PROPERTY, CLASS, MODULE = range(8)
ALWAYS_TRUE, BY_IDENTITY = 1, 2
host_protocols = leaf('protocols', [lltype.Signed])
host_member = functions('guest_member', [lltype.Signed] * 2, lltype.Signed, raises=False)
host_class_member = functions('guest_class_member', [lltype.Signed] * 2, lltype.Signed, raises=False)
keys_version = leaf('keys_version', [lltype.Signed])
order = leaf('order', [lltype.Signed] * 2, lltype.Void)


class CConfig(object):
    _compilation_info_ = internals('pycore_object.h', 'pycore_dict.h')
    DICT = rffi_platform.ConstantInteger('MANAGED_DICT_OFFSET / 8')
    VALID = rffi_platform.ConstantInteger('0xffL << 8 * offsetof(PyDictValues, valid)')
    VALUES = rffi_platform.ConstantInteger('offsetof(PyDictValues, values) / 8')


layout = rffi_platform.configure(CConfig)


class Member(object):
    _immutable_fields_ = ['kind', 'offset', 'values', 'word', 'keys', 'settable']

    def __init__(self, result):
        self.kind = load(result, 0)
        self.offset = load(result, 1)
        self.values = load(result, 2)
        self.word = load(result, 3)
        self.keys = load(result, 4)
        self.settable = load(result, 5) != 0


def ask_member(kind, tag, name, version):
    return Member(host_member(kind, name))


def ask_class_member(kind, tag, name, version):
    return Member(host_class_member(kind, name))


members = LookupDomain(retain_counted).table('member', ask_member, lambda kind, tag, name, version: (), [2])
class_members = LookupDomain(retain_counted).table('class_member', ask_class_member, lambda kind, tag, name, version: (), [2])


def ask_protocols(kind, tag):
    return host_protocols(kind)


protocols = LookupDomain(retain_counted).table('protocols', ask_protocols, lambda kind, tag: (), [])


def follows(value, protocol):
    if not isinstance(value, Ref):
        return False
    kind = fixed(load(value.word & ~3, objects['TYPE']))
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    return tag != 0 and protocols.find(kind, tag) & protocol != 0


@describes('TO_BOOL')
def always_true(held, code, tstate, pc, oparg):
    value = held.peek(1)
    if not follows(value, ALWAYS_TRUE):
        return DECLINED
    held.pop()
    held.push(truth(True))
    close(held, code, pc, value)
    return pc + 3


@describes('COMPARE_OP')
def compare_identity(held, code, tstate, pc, oparg):
    right, left = held.peek(1), held.peek(2)
    if oparg >> 5 != EQUAL and oparg >> 5 != NOT_EQUAL or not follows(left, BY_IDENTITY) or not follows(right, BY_IDENTITY):
        return DECLINED
    assert isinstance(left, Ref)
    assert isinstance(right, Ref)
    same = left.word & ~3 == right.word & ~3
    held.pop()
    held.pop()
    held.push(truth(same == (oparg >> 5 == EQUAL)))
    close(held, code, pc, right)
    close(held, code, pc, left)
    return pc + 1


def member_of(address, name):
    kind = fixed(load(address, objects['TYPE']))
    tag = fixed(load_int(kind, objects['VERSION'])) if kind != 0 else 0
    if tag == 0:
        return None
    member = members.find(kind, tag, name, 0)
    if member.kind == CLASS:
        cls = fixed(address)
        version = fixed(load_int(cls, objects['VERSION'])) if cls != 0 else 0
        if version == 0:
            return None
        member = class_members.find(cls, tag, name, version)
    elif member.keys != 0:
        version = load_int(member.keys, 0)
        version = fixed(version if version != 0 else keys_version(member.keys))
        if version == 0:
            return None
        member = members.find(kind, tag, name, version)
    if member.kind == OTHER or member.values != 0 and load(address, member.values) & layout['VALID'] == 0:
        return None
    return member


@describes('LOAD_ATTR')
def load_attr(held, code, tstate, pc, oparg):
    owner = held.peek(1)
    if not isinstance(owner, Ref):
        return DECLINED
    address = owner.word & ~3
    name = name_of(code, oparg >> 1)
    member = member_of(address, name)
    if member is None or member.kind == PROPERTY:
        return DECLINED
    if member.kind == METHOD:
        if oparg & 1 == 0:
            return DECLINED
        held.put(1, Ref(owned(member.word | 1)))
        held.push(Ref(owner.word))
        return pc + 9
    if member.kind == MODULE:
        scope = fixed(load(address, member.offset))
        found = bindings.find(scope, scope, name, hash_of(name)) if scope != 0 else 0
    else:
        found = member.word if member.kind == ATTRIBUTE else load(address, member.offset)
    if found == 0:
        return DECLINED
    held.put(1, Ref(owned(found | 1)))
    if oparg & 1:
        held.push(Ref(1))
    discard(held, code, pc, owner.word)
    return pc + 9


@describes('STORE_ATTR')
def store_attr(held, code, tstate, pc, oparg):
    owner = held.peek(1)
    if not isinstance(owner, Ref):
        return DECLINED
    address = owner.word & ~3
    member = member_of(address, name_of(code, oparg))
    if member is None or not member.settable or member.kind != SLOT and (
            member.kind != FIELD or load(address, layout['DICT']) != 0):
        return DECLINED
    old = load(address, member.offset)
    store(address, member.offset, take(held, 2))
    held.pop()
    held.pop()
    if old != 0:
        discard_object(held, code, pc, old)
    elif member.kind == FIELD:
        order(address + 8 * member.values, member.offset - member.values - layout['VALUES'])
    discard(held, code, pc, owner.word)
    return pc + 4
