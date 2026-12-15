import unittest

from meshcore_ip.ipv4 import network_of, prefix_of, should_forward, subnet_cidr


class Ipv4Tests(unittest.TestCase):
    def test_subnet_24(self):
        self.assertEqual(network_of("10.91.0.5", "255.255.255.0"), "10.91.0.0")
        self.assertEqual(prefix_of("255.255.255.0"), 24)
        self.assertEqual(subnet_cidr("10.91.0.5", "255.255.255.0"), "10.91.0.0/24")

    def test_drops_broadcast(self):
        pkt = b"\x45" + b"\x00" * 11 + b"\x0a\x5b\x00\x01" + b"\x0a\x5b\x00\xff" + b"\x00" * 8
        self.assertFalse(should_forward(pkt))


if __name__ == "__main__":
    unittest.main()
