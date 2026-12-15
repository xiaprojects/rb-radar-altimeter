"""The bridge keys and codes of RALT-IF v1.0 (docs/RALT-IF-v1.0.md).

Every key on the float bridge is shared with every other addon and with RB-01
itself, hence the "ralt" prefix on all of them.
"""

# RB-01 -> addon: setpoints (levels). An absent key means the config's default.
KEY_ENABLE = "raltenable"       # 0/1: sensor and publishing
KEY_CALLOUTS = "raltcallouts"   # 0/1: callouts (the height is published either way)

# RB-01 -> addon: commands (edges), the template's exactly-once procedure.
KEY_CMD = "raltcmd"             # command code, read only when raltseq changes
KEY_ARG = "raltarg"             # the command's argument
KEY_SEQ = "raltseq"             # 1..SEQ_MAX, a new value for every command

# Addon -> RB-01, the status payload. All integers.
KEY_STATUS = "raltstatus"                   # STATUS_*
KEY_SOURCE = "raltsource"                   # SOURCE_*
KEY_FT = "raltft"                           # ft above ground, offset applied; 0 while not valid
KEY_VALID = "raltvalid"                     # 0/1
KEY_VS = "raltvs"                           # fpm, filtered, negative descending
KEY_ARMED = "raltarmed"                     # ft, the highest callout still armed, 0 if none
KEY_LAST = "raltlast"                       # ft, the last height called, 0 if none
KEY_ENABLE_ACTIVE = "raltenableactive"      # 0/1, the enable in force
KEY_CALLOUTS_ACTIVE = "raltcalloutsactive"  # 0/1, the callouts setpoint in force
KEY_OFFSET = "raltoffset"                   # 0.1 ft, the installation offset in use
KEY_ALIVE = "raltalive"                     # 1..SEQ_MAX, +1 on every keepalive

# Addon -> RB-01, the response to a command. Always posted together.
KEY_ACK = "raltack"   # the raltseq answered
KEY_RC = "raltrc"     # RC_*
KEY_RET = "raltret"   # the command's result

#: Go out as soon as they change.
STATE_KEYS = (KEY_STATUS, KEY_SOURCE, KEY_VALID, KEY_ARMED, KEY_LAST,
              KEY_ENABLE_ACTIVE, KEY_CALLOUTS_ACTIVE, KEY_OFFSET)
#: Rate limited, with a deadband that depends on the height (publisher.py).
METER_KEYS = (KEY_FT, KEY_VS)
STATUS_KEYS = STATE_KEYS + METER_KEYS

STATUS_STOPPED = 0       # raltenable 0
STATUS_RUNNING = 1
STATUS_FAULT = 2         # the source stopped answering (stale)
STATUS_NO_SENSOR = 3     # the device could not be opened
STATUS_OUT_OF_RANGE = 4  # above the sensor's maximum, or no field near: normal in cruise

SOURCE_RADAR, SOURCE_GPS_FIELD, SOURCE_GPS_GRID, SOURCE_SIM = 0, 1, 2, 3
SOURCE_NAMES = {SOURCE_RADAR: "radar", SOURCE_GPS_FIELD: "gps_field",
                SOURCE_GPS_GRID: "gps_grid", SOURCE_SIM: "sim"}
SOURCE_CODES = {v: k for k, v in SOURCE_NAMES.items()}

CMD_PING = 1      # ret = arg, an integer within +-MAX_EXACT
CMD_ZERO = 2      # on the ground: the current reading becomes the offset; ret = offset in 0.1 ft
CMD_TESTCALL = 3  # on the ground: raise the callout of height arg once; ret = arg
CMD_SOURCE = 4    # arg = SOURCE_*; ret = the source now in force

RC_OK = 0
RC_UNKNOWN = 1   # no such command
RC_BAD_ARG = 2   # the argument is out of range
RC_STALE = 3     # sent while the addon was not listening: not executed
RC_REFUSED = 4   # not now: in flight, or no valid reading

#: Where raltseq and raltalive wrap back to 1. 0 means "none".
SEQ_MAX = 65535
#: The largest integer a float32 holds exactly. RB-01 stores every bridge value
#: as float32, so an integer above this does not come back as sent.
MAX_EXACT = 1 << 24
