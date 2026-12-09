"""v3.5.33: checks of the numbers people type into the app (stability check, own values, memory-test length).

Pure functions without tkinter, so they are unit-tested on every push (tests/test_v3533.py). Each check returns
(value, None) or (None, message) - the message says which field is wrong, the allowed range and an example, instead of
silently clamping a typo (e.g. "+60" mV, "27000" MHz or "0" minutes) to something the person did not mean."""

# Sanity ranges. The driver checks its own limits again when the values are applied; these only catch typos.
MINUTES = (2, 240)          # stability check duration
VRAM_MINUTES = (1, 240)     # "Only tune the memory": length of the final memory test
UV_MV = (-200, 0)           # voltage offset: RDNA 4 drivers offer -200 .. 0 mV; undervolting = negative
VRAM_MHZ = (1000, 4000)     # memory clock as Adrenalin shows it (RX 9070 XT factory 2518 MHz)
POWER_PCT = (-50, 50)       # power limit in percent (Adrenalin: about -30 .. +10)

# English source texts (translated in i18n_<code>.py); {lo} / {hi} are filled in by check_*().
MSG_MINUTES = "Duration: please enter a whole number of minutes from {lo} to {hi}."
MSG_VRAM_MINUTES = "Memory test length: please enter a whole number of minutes from {lo} to {hi}."
MSG_UV = "Voltage: please enter a whole number from {lo} to {hi} mV, e.g. -60 (undervolting means a negative value)."
MSG_VRAM = "Memory: please enter the clock in MHz from {lo} to {hi}, e.g. 2700 – or leave it empty for the factory clock."
MSG_POWER = "Power limit: please enter a whole number from {lo} to {hi} %, e.g. 0."


def parse_int(text):
    """'-60', ' 2700 ', '+5', '−60' (typographic minus) -> int; anything else -> None."""
    t = str(text if text is not None else "").strip().replace("−", "-").replace(" ", "")
    if t.startswith("+"):
        t = t[1:]
    if not t or not (t.lstrip("-").isdigit()) or t.count("-") > 1:
        return None
    return int(t)


def _ranged(text, rng, msg, translate):
    v = parse_int(text)
    if v is None or not (rng[0] <= v <= rng[1]):
        return None, translate(msg).format(lo=rng[0], hi=rng[1])
    return v, None


def check_minutes(text, translate=str):
    return _ranged(text, MINUTES, MSG_MINUTES, translate)


def check_vram_minutes(text, translate=str):
    return _ranged(text, VRAM_MINUTES, MSG_VRAM_MINUTES, translate)


def check_own_values(uv_text, vram_text, pl_text, translate=str):
    """Own values of the stability check -> ((uv, vram|None, pl), None) or (None, message). Empty voltage / power = 0."""
    uv, err = _ranged(uv_text if str(uv_text or "").strip() else "0", UV_MV, MSG_UV, translate)
    if err:
        return None, err
    vram = None
    if str(vram_text or "").strip():
        vram, err = _ranged(vram_text, VRAM_MHZ, MSG_VRAM, translate)
        if err:
            return None, err
    pl, err = _ranged(pl_text if str(pl_text or "").strip() else "0", POWER_PCT, MSG_POWER, translate)
    if err:
        return None, err
    return (uv, vram, pl), None
