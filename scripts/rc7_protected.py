"""Preserve RC6 and all previous candidates and evidence for RC7."""
import rc4_protected as protected

protected.BASELINE = protected.ROOT / '.cache/btux/rc7-protected-baseline.json'

if __name__ == '__main__':
    protected.main()
