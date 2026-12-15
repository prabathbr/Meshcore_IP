import unittest

from meshcore_ip.framing import CHUNK, DATAGRAM_SIZE, HEADER_LEN, Reassembler, fragment


class FramingTests(unittest.TestCase):
    def test_datagram_size_is_100(self):
        self.assertEqual(DATAGRAM_SIZE, 100)
        self.assertEqual(HEADER_LEN + CHUNK, 100)

    def test_small_ping_is_one_frame(self):
        packet = b"\x45" + b"\x00" * 59
        frames = fragment(packet, 7)
        self.assertEqual(len(frames), 1)
        self.assertLessEqual(len(frames[0]), 100)
        self.assertEqual(Reassembler().push(frames[0]), packet)

    def test_reassemble_many_chunks(self):
        packet = bytes(range(256)) * 2
        frames = fragment(packet, 9)
        self.assertGreater(len(frames), 1)
        self.assertTrue(all(len(f) <= DATAGRAM_SIZE for f in frames))
        box = Reassembler()
        out = None
        for frame in frames:
            out = box.push(frame)
        self.assertEqual(out, packet)

    def test_out_of_order(self):
        packet = b"A" * (CHUNK * 2 + 10)
        frames = fragment(packet, 3)
        self.assertEqual(len(frames), 3)
        box = Reassembler()
        self.assertIsNone(box.push(frames[2]))
        self.assertIsNone(box.push(frames[0]))
        self.assertEqual(box.push(frames[1]), packet)

    def test_custom_datagram_size(self):
        packet = b"\x45" + b"\x00" * 59
        frames = fragment(packet, 1, datagram_size=80)
        self.assertEqual(len(frames), 1)
        self.assertLessEqual(len(frames[0]), 80)
        self.assertEqual(Reassembler().push(frames[0]), packet)
        big = b"X" * 200
        frames = fragment(big, 2, datagram_size=80)
        self.assertTrue(all(len(f) <= 80 for f in frames))
        box = Reassembler()
        out = None
        for frame in frames:
            out = box.push(frame)
        self.assertEqual(out, big)


if __name__ == "__main__":
    unittest.main()
