from contextlib import nullcontext
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from top2048 import sram6264 as ram


class Bus:
    def __init__(self):
        self.data = bytearray(8192)

    def send(self, frame):
        if frame.startswith(ram.IDLE):
            return
        assert len(frame) == 1024
        for offset in range(0, len(frame), 32):
            cycle = frame[offset:offset+32]
            assert cycle[0] == 17 and cycle[3:12:2] == bytes([31, 30, 27, 29, 8])
            address = int(f"{cycle[1]:08b}"[::-1], 2)
            for bit, cmd in enumerate(cycle[2:12:2], 8):
                assert cmd in (8, 9)
                address |= (cmd == 8) << bit
            assert cycle[12] == 18 and cycle[14:22] == bytes([9, 26, 9, 33, 8, 33, 8, 26])
            self.data[address] = cycle[13]


class Test6264(TestCase):
    def simulate(self, fault=False):
        bus = Bus()

        def read(*args, **kwargs):
            if fault:
                bus.data[8191] ^= 128
            return bus.data

        with patch.object(ram, "parallel_session", return_value=nullcontext(bus)), \
             patch.object(ram, "read_parallel_blocks", read), patch.object(ram.time, "sleep"):
            return ram.run_6264(Path("."))

    def test_patterns(self):
        result = self.simulate()
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["passes"]), 16)

    def test_fault(self):
        result = self.simulate(True)
        self.assertFalse(result["passed"])
        self.assertEqual(result["first_errors"][0]["address"], "0x1FFF")
        self.assertEqual(result["first_errors"][0]["xor"], 128)
