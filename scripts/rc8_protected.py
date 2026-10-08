"""Freeze RC7 and all historical assets/evidence before isolated RC8 work."""
import rc4_protected as protected

protected.BASELINE = protected.ROOT / '.cache/btux/rc8-protected-baseline.json'

if __name__ == '__main__':
    protected.main()
