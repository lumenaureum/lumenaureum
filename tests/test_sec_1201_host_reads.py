import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hostfiles

class Liar:

    def stat(self, name):
        return 10

    def get_stream(self, name, writer):
        for _ in range(100):
            writer.write(b"x" * 1024)

class Honest:
    def __init__(self, data):
        self.data = data

    def stat(self, name):
        return len(self.data) if self.data is not None else None

    def get_stream(self, name, writer):
        writer.write(self.data)

def test_a_file_the_host_says_is_too_big_is_never_fetched():
    class Big(Honest):
        def get_stream(self, name, writer):
            raise AssertionError("fetched")
    with pytest.raises(hostfiles.TooBig):
        hostfiles.read_capped(Big(b"y" * 5000), "g/seen.txt", 4096)

def test_a_host_that_lies_about_the_size_is_stopped_at_the_cap():
    with pytest.raises(hostfiles.TooBig):
        hostfiles.read_capped(Liar(), "g/seen.txt", 4096)

def test_within_the_cap_it_reads_as_before():
    assert hostfiles.read_capped(Honest(b"2026-12-01T10:00:00Z"), "g/seen.txt", hostfiles.STATE_MAX) == b"2026-12-01T10:00:00Z"
    assert hostfiles.read_capped(Honest(None), "g/seen.txt") is None

def test_a_state_file_through_the_name_layer_is_capped_too():
    class B:
        def stat(self, name):
            return 10 if name.endswith(".php") else None

        def get_stream(self, name, writer):
            for _ in range(200):
                writer.write(b"x" * 1024)
    hf = hostfiles.HostFiles(B(), lambda folder: None)
    with pytest.raises(hostfiles.TooBig):
        hf.get_stream("gtest1/seen.txt", io.BytesIO())

