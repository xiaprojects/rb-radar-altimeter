"""/boot/firmware/rb/rb-radar-altimeter.json (config/rb-radar-altimeter.json is
the default, docs/RALT-IF-v1.0.md "Configuration"). A key missing from the file
keeps its default, so an old file keeps working after an update."""

from __future__ import annotations

import copy
import json

from .protocol import SOURCE_CODES

__all__ = ["DEFAULTS", "ConfigError", "load", "set_bridge_base", "validate"]

DEFAULTS = {
    "version": "1.0",
    "bridge": {
        "ws_url": "ws://127.0.0.1/bridge/float/ws",
        "rest_url": "http://127.0.0.1/bridge/float",
        "ws_reconnect_min_s": 0.5,
        "ws_reconnect_max_s": 30.0,
        "ws_grace_s": 5.0,
        "http_timeout_s": 0.8,
    },
    "rb01": {
        "alert_url": "http://127.0.0.1/alert",
        "mapping_url": "http://127.0.0.1/settings/alertsMapping.json",
        "airfields_url": "http://127.0.0.1/settings/db.airfields.json",
        "situation_ws": "ws://127.0.0.1/situation",
        "status_ws": "ws://127.0.0.1/status",
        "alert_timeout_s": 0.3,
        "mapping_poll_s": 60.0,
    },
    # Height-dependent publishing of raltft (docs/RALT-IF-v1.0.md, "Publish policy").
    "publish": {
        "keepalive_s": 5.0,
        "high_ft": 1000,
        "low_ft": 200,
        "deadband_ft": [50, 10, 1],      # above high_ft, between, below low_ft
        "period_s": [2.0, 0.5, 0.2],
        "vs_deadband_fpm": 50,
    },
    "sensor": {
        "enabled": True,
        "source": "gps_field",
        "period_s": 0.05,                # the tick: 20 Hz
        "stale_s": 0.5,                  # radar and sim; the GPS sources allow their own rate
        "vs_window_s": 2.0,              # least-squares slope over this many seconds
        "radar": {
            # D1: the sensor is not known yet. "line" reads one number per line;
            # see sources.py, "TODO(D1)", for a driver of the builder's model.
            "driver": "line",
            "device": "/dev/ttyUSB0",
            "baud": 115200,
            "unit": "m",                 # m, ft or cm
            "regex": "",                 # optional, its first group is the number
            "max_range_ft": 2500,
            "min_range_ft": 1,
            "offset_ft": 0.0,
        },
        "gps_field": {"max_distance_nm": 3.0, "switch_margin_nm": 0.3, "stale_s": 2.0},
        "gps_grid": {"stale_s": 3.0},
        "sim": {"profile": "circuits"},
    },
    "validity": {"max_bank_deg": 30, "max_pitch_deg": 20},
    "callouts": {
        "enabled": True,
        "heights_ft": [200, 100, 50, 40, 30, 20, 10],
        "minimums_ft": 0,
        "arm_above_ft": 300,
        "arm_for_s": 2.0,
        "rearm_margin_ft": 20,
        "rearm_margin_pct": 20,
        "min_sink_fpm": 100,
        "min_ground_speed_kt": 35,
        "valid_for_s": 0.5,
        "landed_below_ft": 3,
        "landed_for_s": 3.0,
        "fail_after_s": 2.0,
        "speech": "recorded",
        "speech_by_height": {},
        "tts_text": {"200": "two hundred", "100": "one hundred"},
        "fail_alert": True,
        "max_per_s": 2,
    },
    "log": {"level": "INFO"},
}

#: Heights below this may not be spoken by TTS (D4: rbvoice latency unmeasured).
TTS_MIN_FT = 100


class ConfigError(ValueError):
    pass


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(path: str | None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                cfg = _merge(cfg, json.load(f))
        except (OSError, json.JSONDecodeError) as e:
            raise ConfigError(f"{path}: {e}") from e
    validate(cfg)
    return cfg


def set_bridge_base(cfg: dict, base: str) -> None:
    """Point every RB-01 URL at one host, e.g. http://127.0.0.1:8080 for
    tools/mock_bridge.py."""
    base = base.rstrip("/")
    ws = "ws" + base.removeprefix("http")
    cfg["bridge"]["rest_url"] = base + "/bridge/float"
    cfg["bridge"]["ws_url"] = ws + "/bridge/float/ws"
    r = cfg["rb01"]
    r["alert_url"] = base + "/alert"
    r["mapping_url"] = base + "/settings/alertsMapping.json"
    r["airfields_url"] = base + "/settings/db.airfields.json"
    r["situation_ws"] = ws + "/situation"
    r["status_ws"] = ws + "/status"


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate(cfg: dict) -> None:
    b, r, p, s, v, c = (cfg["bridge"], cfg["rb01"], cfg["publish"], cfg["sensor"],
                        cfg["validity"], cfg["callouts"])
    rad = s["radar"]
    heights = c["heights_ft"]
    checks = [
        (str(b["ws_url"]).startswith("ws"), "bridge.ws_url must start with ws:// or wss://"),
        (str(b["rest_url"]).startswith("http"), "bridge.rest_url must start with http:// or https://"),
        (_num(b["ws_reconnect_min_s"]) and _num(b["ws_reconnect_max_s"])
         and 0 < b["ws_reconnect_min_s"] <= b["ws_reconnect_max_s"],
         "bridge.ws_reconnect_min_s must be > 0 and <= ws_reconnect_max_s"),
        (_num(b["http_timeout_s"]) and b["http_timeout_s"] > 0, "bridge.http_timeout_s must be > 0"),
        (_num(b["ws_grace_s"]) and b["ws_grace_s"] >= 0, "bridge.ws_grace_s must be >= 0"),
        (all(str(r[k]).startswith("http") for k in ("alert_url", "mapping_url", "airfields_url")),
         "rb01 alert_url, mapping_url and airfields_url must be http(s) URLs"),
        (all(str(r[k]).startswith("ws") for k in ("situation_ws", "status_ws")),
         "rb01 situation_ws and status_ws must be ws(s) URLs"),
        (_num(r["alert_timeout_s"]) and 0 < r["alert_timeout_s"] <= 2, "rb01.alert_timeout_s must be in (0, 2]"),
        (_num(r["mapping_poll_s"]) and r["mapping_poll_s"] >= 5, "rb01.mapping_poll_s must be >= 5"),
        (_num(p["keepalive_s"]) and p["keepalive_s"] >= 1, "publish.keepalive_s must be >= 1"),
        (_num(p["high_ft"]) and _num(p["low_ft"]) and 0 < p["low_ft"] < p["high_ft"],
         "publish.low_ft must be > 0 and < high_ft"),
        (isinstance(p["deadband_ft"], list) and len(p["deadband_ft"]) == 3
         and all(_num(x) and x >= 0 for x in p["deadband_ft"]), "publish.deadband_ft: three numbers >= 0"),
        (isinstance(p["period_s"], list) and len(p["period_s"]) == 3
         and all(_num(x) and x >= 0 for x in p["period_s"]), "publish.period_s: three numbers >= 0"),
        (_num(p["vs_deadband_fpm"]) and p["vs_deadband_fpm"] >= 0, "publish.vs_deadband_fpm must be >= 0"),
        (isinstance(s["enabled"], bool), "sensor.enabled must be true or false"),
        (s["source"] in SOURCE_CODES, "sensor.source must be one of " + ", ".join(SOURCE_CODES)),
        (_num(s["period_s"]) and 0.01 <= s["period_s"] <= 1, "sensor.period_s must be in [0.01, 1]"),
        (_num(s["stale_s"]) and s["stale_s"] > 0, "sensor.stale_s must be > 0"),
        (_num(s["vs_window_s"]) and 0.2 <= s["vs_window_s"] <= 10, "sensor.vs_window_s must be in [0.2, 10]"),
        (rad["unit"] in ("m", "ft", "cm"), "sensor.radar.unit must be m, ft or cm"),
        (isinstance(rad["regex"], str), "sensor.radar.regex must be a string"),
        (_num(rad["baud"]) and rad["baud"] > 0, "sensor.radar.baud must be > 0"),
        (_num(rad["min_range_ft"]) and _num(rad["max_range_ft"]) and 0 <= rad["min_range_ft"] < rad["max_range_ft"],
         "sensor.radar.min_range_ft must be >= 0 and < max_range_ft"),
        (_num(rad["offset_ft"]) and abs(rad["offset_ft"]) < 50, "sensor.radar.offset_ft must be within +-50"),
        (_num(s["gps_field"]["max_distance_nm"]) and s["gps_field"]["max_distance_nm"] > 0,
         "sensor.gps_field.max_distance_nm must be > 0"),
        (_num(v["max_bank_deg"]) and 0 < v["max_bank_deg"] <= 90, "validity.max_bank_deg must be in (0, 90]"),
        (_num(v["max_pitch_deg"]) and 0 < v["max_pitch_deg"] <= 90, "validity.max_pitch_deg must be in (0, 90]"),
        (isinstance(c["enabled"], bool), "callouts.enabled must be true or false"),
        (isinstance(heights, list) and heights and all(_num(h) and 0 < h <= 2500 for h in heights)
         and len(set(heights)) == len(heights), "callouts.heights_ft: distinct heights in (0, 2500]"),
        (_num(c["minimums_ft"]) and 0 <= c["minimums_ft"] <= 2500, "callouts.minimums_ft must be in [0, 2500]"),
        (_num(c["arm_above_ft"]) and isinstance(heights, list) and heights
         and all(_num(h) for h in heights) and c["arm_above_ft"] > max(heights + [c["minimums_ft"]]),
         "callouts.arm_above_ft must be above every callout height"),
        (c["speech"] in ("recorded", "tts"), "callouts.speech must be recorded or tts"),
        (isinstance(c["speech_by_height"], dict)
         and all(m in ("recorded", "tts") for m in c["speech_by_height"].values()),
         "callouts.speech_by_height values must be recorded or tts"),
        (isinstance(c["tts_text"], dict) and all(isinstance(t, str) for t in c["tts_text"].values()),
         "callouts.tts_text values must be strings"),
        (_num(c["max_per_s"]) and c["max_per_s"] >= 1, "callouts.max_per_s must be >= 1"),
    ]
    for k in ("arm_for_s", "rearm_margin_ft", "rearm_margin_pct", "min_sink_fpm", "min_ground_speed_kt",
              "valid_for_s", "landed_below_ft", "landed_for_s", "fail_after_s"):
        checks.append((_num(c[k]) and c[k] >= 0, f"callouts.{k} must be a number >= 0"))
    errors = [msg for ok, msg in checks if not ok]
    if errors:
        raise ConfigError("invalid configuration: " + "; ".join(errors))


def speech_for(cfg_callouts: dict, height: int) -> str:
    """The Tts field to send for a height: "" (recorded voice) unless speech is
    tts for it, there is a text, and the height is at least TTS_MIN_FT."""
    mode = cfg_callouts["speech_by_height"].get(str(height), cfg_callouts["speech"])
    text = cfg_callouts["tts_text"].get(str(height), "")
    if mode == "tts" and text and height >= TTS_MIN_FT:
        return text
    return ""
