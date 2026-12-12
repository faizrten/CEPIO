"""Test-only process entrypoint; never used by the deployed CEPIO host."""

import os

from cepio.passport_transport import build_passport_qualification_app
from passport_runtime_support import World


def create_app():
    world = World(os.environ["CEPIO_PASSPORT_TEST_ROOT"], initialize=False)
    return build_passport_qualification_app(world.boundary())
