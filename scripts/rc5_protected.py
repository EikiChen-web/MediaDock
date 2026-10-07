"""Freeze RC4 and all earlier package/evidence identities without replacing them."""
from pathlib import Path
import rc4_protected as protected

protected.BASELINE = protected.ROOT / '.cache/btux/rc5-protected-baseline.json'

if __name__ == '__main__':
    protected.main()
