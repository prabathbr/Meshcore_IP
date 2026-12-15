"""Two-radio same-host tunnel. Ports/channel/IPs come from flags or env."""

from meshcore_ip.cli import main
import sys

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "dual", *sys.argv[1:]]
    raise SystemExit(main())
