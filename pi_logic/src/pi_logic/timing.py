"""Sample-rate arithmetic for the PWM pacing clock."""
PLLD_HZ = 500_000_000
CLOCK_DIVIDER = 50                     # PWM clock = 10 MHz
PWM_CLOCK_HZ = PLLD_HZ // CLOCK_DIVIDER
MIN_RANGE = 10                         # so at most 1 MHz
MAX_RATE_HZ = PWM_CLOCK_HZ // MIN_RANGE
MIN_RATE_HZ = 1


def pacing(sample_rate_hz):
    """Return (clock divider, PWM range, actual sample rate in Hz)."""
    if not MIN_RATE_HZ <= sample_rate_hz <= MAX_RATE_HZ:
        raise ValueError(f'sample rate must be {MIN_RATE_HZ}..{MAX_RATE_HZ} Hz, got {sample_rate_hz}')
    rng = max(MIN_RANGE, round(PWM_CLOCK_HZ / sample_rate_hz))
    return CLOCK_DIVIDER, rng, PWM_CLOCK_HZ / rng
