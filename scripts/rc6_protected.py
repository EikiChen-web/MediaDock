"""Preserve RC5 and all earlier candidates and evidence for the RC6 repair."""
import rc4_protected as protected

protected.BASELINE = protected.ROOT / '.cache/btux/rc6-protected-baseline.json'

if __name__ == '__main__':
    protected.main()
