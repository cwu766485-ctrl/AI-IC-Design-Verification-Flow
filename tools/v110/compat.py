"""Explicit, process-local compatibility for legacy public RTL. Never change the DUT."""
from contextlib import contextmanager
from runtime.hardware.rtl_ast import ALLOW_FORWARD_REFERENCES
from tools.v14r5.packet import OBS_DESCRIPTOR
import re

from tools.v14r2.spectrum import require

PROFILES = ('strict','forward','separate')


@contextmanager
def profile(mode):
    require(mode in PROFILES, 'unsupported profile')
    token = ALLOW_FORWARD_REFERENCES.set(mode=='forward')
    descriptor = OBS_DESCRIPTOR.set(separated if mode=='separate' else None)
    try:
        yield
    finally:
        ALLOW_FORWARD_REFERENCES.reset(token)
        OBS_DESCRIPTOR.reset(descriptor)


def separated(bench):
    # Change the descriptor only. Source programs cannot supply completion records
    # from incidental stdout. All descriptor output is still parsed strictly.
    replacement = '$fdisplay(32\'h80000002,'
    updated,count = re.subn(r'\$display\(\s*(?="OBS %0d %b"\s*,)',replacement,bench)
    require(count>0 and count==bench.count('"OBS %0d %b"'), 'unrecognized observation writer')
    return updated
