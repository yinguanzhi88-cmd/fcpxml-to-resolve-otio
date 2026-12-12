#!/usr/bin/env python3
"""
General FCPXML / FCPXMLD -> DaVinci Resolve Native OTIO (.otio) Converter

Features:
- Flattens multicam clips (<mc-clip>) to their selected angle's source asset,
  adjusting start times, <timeMap> values, transform keyframes, and preserving Reel metadata.
- Unwraps <clip><video> compound-style containers to direct source clips.
- Maps all <adjust-transform> (scale, position, rotation, and keyframes) to Resolve_OTIO Transform.
- Maps all <adjust-blend> (opacity fadeIn, fadeOut, keyframes, scalar amount) to Resolve_OTIO Composite.
- Maps Solid Color <video> generators (e.g., 自定/Custom, 白色/White) to Resolve GeneratorReference.1 (Solid Color).
- Maps <transition> (交叉叠化, 光流/Smooth Cut, etc.) to Resolve Transition.1.
- Maps all <timeMap> speed changes (constant AND multi-segment / smooth2 ramps) using exact
  LinearTimeWarp.1 when on-grid or seconds-based TimeEffect.1 curves otherwise, eliminating sub-frame
  snapping and compound clips so Remote Grading works directly.
- Preserves disabled clip state (enabled="0") and unwraps <sync-clip> / <ref-clip> containers.
- Snaps FCPXML nanosecond / 12800-tick float jitter near integer frames (in native media fps).
- Optionally resolves original camera files under --media-root and probes exact fps/TC via ffprobe.
"""

from __future__ import annotations

import argparse
import copy
import html
import json
import math
import os
import shutil
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
from fractions import Fraction


FRAME_SAMPLING_MAP: dict[str, tuple[int, int | None]] = {
    "nearest-neighbor": (1, None),       # RETIME_NEAREST
    "frame-blending": (2, None),         # RETIME_FRAME_BLEND
    "optical-flow-classic": (3, 2),      # RETIME_OPTICAL_FLOW + MOTION_EST_STANDARD_BETTER
    "optical-flow": (3, 4),              # RETIME_OPTICAL_FLOW + MOTION_EST_ENHANCED_BETTER
    "optical-flow-frc": (3, 5),          # RETIME_OPTICAL_FLOW + MOTION_EST_SPEED_WARP_BETTER (ML Smooth Slo-Mo)
}


def frac(s: str | None) -> Fraction:
    if s is None:
        return Fraction(0)
    return Fraction(s.rstrip("s"))


def fmt_frac(v: Fraction) -> str:
    if v == 0:
        return "0s"
    if v.denominator == 1:
        return f"{v.numerator}s"
    return f"{v.numerator}/{v.denominator}s"


def tc_to_frames(tc_str: str | None, fps: int) -> int:
    if not tc_str:
        return 0
    is_df = ";" in tc_str
    parts = [int(x) for x in tc_str.replace(";", ":").split(":")]
    hh, mm, ss, ff = parts
    if is_df and fps in (30, 60):
        drop = 2 if fps == 30 else 4
        total_mins = hh * 60 + mm
        dropped = drop * (total_mins - total_mins // 10)
        return ((hh * 3600) + (mm * 60) + ss) * fps + ff - dropped
    return ((hh * 3600) + (mm * 60) + ss) * fps + ff


def make_rt(val: float, rate: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": float(val)}


def make_tr(start_val: float, dur_val: float, rate: float) -> dict:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "duration": make_rt(dur_val, rate),
        "start_time": make_rt(start_val, rate),
    }


def make_gap(dur_f: float, rate: float) -> dict:
    return {
        "OTIO_SCHEMA": "Gap.1",
        "metadata": {},
        "name": "",
        "source_range": make_tr(0.0, snap_near_int(dur_f, tol=0.005), rate),
        "effects": [],
        "markers": [],
        "enabled": True,
    }


LEADING_GAP_PLACEHOLDER_NAME = "开头空白占位 (Leading Gap)"


def make_leading_blank_clip(dur_f: float, rate: float) -> dict:
    """Creates a disabled black Solid Color anchor so Resolve/copy-paste never strips leading timeline gaps."""
    return {
        "OTIO_SCHEMA": "Clip.2",
        "metadata": {"Resolve_OTIO": {}},
        "name": LEADING_GAP_PLACEHOLDER_NAME,
        "source_range": make_tr(0.0, snap_near_int(dur_f, tol=0.005), rate),
        "effects": [],
        "markers": [],
        "enabled": False,
        "media_references": {
            "DEFAULT_MEDIA": {
                "OTIO_SCHEMA": "GeneratorReference.1",
                "metadata": {"Resolve_OTIO": {"Generator Type": "Solid Color"}},
                "name": "Solid Color",
                "available_range": None,
                "available_image_bounds": None,
                "generator_kind": "SolidColor",
                "parameters": {
                    "Resolve_OTIO": [
                        {
                            "Effect Name": "Solid Color",
                            "Enabled": True,
                            "Name": "Solid Color",
                            "Parameters": [
                                {
                                    "Default Parameter Value": "#000000",
                                    "Parameter ID": "color",
                                    "Parameter Value": "#000000",
                                    "Variant Type": "Color",
                                }
                            ],
                            "Type": 22,
                        }
                    ]
                },
            }
        },
        "active_media_reference_key": "DEFAULT_MEDIA",
    }


def snap_near_int(val: float, tol: float = 0.002) -> float:
    nearest = round(val)
    if abs(val - nearest) <= tol:
        return float(nearest)
    return val


class TimeMapEvaluator:
    """Evaluates FCPXML <timeMap>, including exact smooth2 corner Cubic Bezier zones (P0=A, P1=P, P2=P, P3=B)."""

    def __init__(self, tm_el):
        self.pts = []
        for p in tm_el.findall("timept"):
            t = float(frac(p.get("time")))
            v = float(frac(p.get("value")))
            in_t = float(frac(p.get("inTime"))) if p.get("inTime") else 0.0
            out_t = float(frac(p.get("outTime"))) if p.get("outTime") else 0.0
            interp = p.get("interp", "linear")
            self.pts.append({"t": t, "v": v, "in_t": in_t, "out_t": out_t, "interp": interp})

    @staticmethod
    def _eval_corner_bezier(pk: dict, s_prev: float, s_next: float, t: float) -> float:
        at = pk["t"] - pk["in_t"]
        bt = pk["t"] + pk["out_t"]
        if bt <= at:
            return pk["v"]
        av = pk["v"] - s_prev * pk["in_t"]
        bv = pk["v"] + s_next * pk["out_t"]
        lo, hi = 0.0, 1.0
        for _ in range(55):
            m = 0.5 * (lo + hi)
            om = 1.0 - m
            tu = (om**3) * at + (3.0 * om * om * m + 3.0 * om * m * m) * pk["t"] + (m**3) * bt
            if tu < t:
                lo = m
            else:
                hi = m
        u = 0.5 * (lo + hi)
        ou = 1.0 - u
        return (ou**3) * av + (3.0 * ou * ou * u + 3.0 * ou * u * u) * pk["v"] + (u**3) * bv

    def eval(self, t: float) -> float:
        pts = self.pts
        if len(pts) < 2:
            return t
        if t <= pts[0]["t"]:
            s = (pts[1]["v"] - pts[0]["v"]) / (pts[1]["t"] - pts[0]["t"])
            return pts[0]["v"] + (t - pts[0]["t"]) * s
        if t >= pts[-1]["t"]:
            s = (pts[-1]["v"] - pts[-2]["v"]) / (pts[-1]["t"] - pts[-2]["t"])
            return pts[-1]["v"] + (t - pts[-1]["t"]) * s

        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            if p0["t"] <= t <= p1["t"]:
                dt = p1["t"] - p0["t"]
                if dt <= 0:
                    return p0["v"]
                slope = (p1["v"] - p0["v"]) / dt

                if i > 0 and p0["interp"] == "smooth2" and p0["out_t"] > 0 and t < p0["t"] + p0["out_t"]:
                    prev_p = pts[i - 1]
                    s_prev = (p0["v"] - prev_p["v"]) / (p0["t"] - prev_p["t"])
                    return self._eval_corner_bezier(p0, s_prev, slope, t)

                if i + 1 < len(pts) - 1 and p1["interp"] == "smooth2" and p1["in_t"] > 0 and t > p1["t"] - p1["in_t"]:
                    next_p = pts[i + 2]
                    s_next = (next_p["v"] - p1["v"]) / (next_p["t"] - p1["t"])
                    return self._eval_corner_bezier(p1, slope, s_next, t)

                return p0["v"] + (t - p0["t"]) * slope
        return pts[-1]["v"]

    def has_interior_curve(self, c_start: float, c_end: float) -> bool:
        for i, p in enumerate(self.pts):
            if c_start < p["t"] < c_end:
                return True
            if p["out_t"] > 0 and i > 0 and p["t"] < c_end and c_start < p["t"] + p["out_t"]:
                return True
            if p["in_t"] > 0 and i + 1 < len(self.pts) and p["t"] - p["in_t"] < c_end and c_start < p["t"]:
                return True
        return False


def find_media_index(media_root: str | None) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    if not media_root or not os.path.isdir(media_root):
        return index
    media_exts = {".mov", ".mp4", ".mxf", ".r3d", ".braw", ".avi", ".mkv", ".wav", ".mp3", ".aac", ".m4a", ".aif", ".aiff", ".flac"}
    for dirpath, _, filenames in os.walk(media_root):
        for fn in filenames:
            if fn.startswith("._"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in media_exts:
                stem = os.path.splitext(fn)[0].lower()
                index.setdefault(stem, []).append(os.path.join(dirpath, fn))
    return index


def probe_media(fpath: str, cache: dict) -> dict | None:
    if fpath in cache:
        return cache[fpath]
    if not os.path.exists(fpath) or not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.check_output(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", fpath],
            timeout=10,
        )
        d = json.loads(out)
        vs = next(s for s in d["streams"] if s["codec_type"] == "video")
        r_fps = Fraction(vs["r_frame_rate"])
        fps_float = float(r_fps)
        fps_int = int(round(fps_float))
        tc = vs.get("tags", {}).get("timecode") or d["format"].get("tags", {}).get("timecode")
        tc_frames = tc_to_frames(tc, fps_int)
        nb_frames = vs.get("nb_frames")
        dur_frames = int(nb_frames) if nb_frames else int(round(float(d["format"]["duration"]) * fps_float))
        info = {"path": fpath, "fps": fps_float, "fps_int": fps_int, "tc_frames": tc_frames, "dur_frames": dur_frames}
        cache[fpath] = info
        return info
    except Exception:
        return None


def make_transform_effect(tf_el, c_start: Fraction, tl_fps: float, width: int, height: int) -> dict:
    params = []
    aspect = float(height) / float(width) if width else (1080.0 / 1920.0)

    def add_param(pid, default_val, val, min_v, max_v, kfs=None):
        params.append({
            "Default Parameter Value": float(default_val),
            "Key Frames": kfs or {},
            "Parameter ID": pid,
            "Parameter Value": float(val),
            "Variant Type": "Double",
            "maxValue": float(max_v),
            "minValue": float(min_v),
        })

    scale_attr = tf_el.get("scale")
    pos_attr = tf_el.get("position")
    rot_attr = tf_el.get("rotation")

    scale_kfa = tf_el.find("param[@name='scale']/keyframeAnimation")
    if scale_kfa is not None:
        kfs = scale_kfa.findall("keyframe")
        kf_x, kf_y = {}, {}
        for kf in kfs:
            f_off = str(int(round(float((frac(kf.get("time")) - c_start) * tl_fps))))
            sx, sy = [float(z) for z in kf.get("value").split()]
            kf_x[f_off] = {"Value": sx, "Variant Type": "Double"}
            kf_y[f_off] = {"Value": sy, "Variant Type": "Double"}
        sx0, sy0 = [float(z) for z in kfs[0].get("value").split()]
        add_param("transformationZoomX", 1.0, sx0, 0.0, 100.0, kf_x)
        add_param("transformationZoomY", 1.0, sy0, 0.0, 100.0, kf_y)
    elif scale_attr:
        sx, sy = [float(z) for z in scale_attr.split()]
        add_param("transformationZoomX", 1.0, sx, 0.0, 100.0)
        add_param("transformationZoomY", 1.0, sy, 0.0, 100.0)

    pos_param = tf_el.find("param[@name='position']")
    if pos_param is not None:
        direct_kfa = pos_param.find("keyframeAnimation")
        if direct_kfa is not None:
            kfs = direct_kfa.findall("keyframe")
            kf_pan, kf_tilt = {}, {}
            for kf in kfs:
                f_off = str(int(round(float((frac(kf.get("time")) - c_start) * tl_fps))))
                px, py = [float(z) for z in kf.get("value").split()]
                kf_pan[f_off] = {"Value": (px / 100.0) * aspect, "Variant Type": "Double"}
                kf_tilt[f_off] = {"Value": py / 100.0, "Variant Type": "Double"}
            px0, py0 = [float(z) for z in kfs[0].get("value").split()]
            add_param("transformationPan", 0.0, (px0 / 100.0) * aspect, -4.0, 4.0, kf_pan)
            add_param("transformationTilt", 0.0, py0 / 100.0, -4.0, 4.0, kf_tilt)
        else:
            x_kfs = pos_param.findall("param[@name='X']/keyframeAnimation/keyframe")
            y_kfs = pos_param.findall("param[@name='Y']/keyframeAnimation/keyframe")
            if x_kfs:
                kf_pan = {
                    str(int(round(float((frac(kf.get("time")) - c_start) * tl_fps)))): {
                        "Value": (float(kf.get("value")) / 100.0) * aspect,
                        "Variant Type": "Double",
                    }
                    for kf in x_kfs
                }
                add_param("transformationPan", 0.0, (float(x_kfs[0].get("value")) / 100.0) * aspect, -4.0, 4.0, kf_pan)
            if y_kfs:
                kf_tilt = {
                    str(int(round(float((frac(kf.get("time")) - c_start) * tl_fps)))): {
                        "Value": float(kf.get("value")) / 100.0,
                        "Variant Type": "Double",
                    }
                    for kf in y_kfs
                }
                add_param("transformationTilt", 0.0, float(y_kfs[0].get("value")) / 100.0, -4.0, 4.0, kf_tilt)
    elif pos_attr:
        px, py = [float(z) for z in pos_attr.split()]
        if px != 0.0:
            add_param("transformationPan", 0.0, (px / 100.0) * aspect, -4.0, 4.0)
        if py != 0.0:
            add_param("transformationTilt", 0.0, py / 100.0, -4.0, 4.0)

    if rot_attr:
        add_param("transformationRotationAngle", 0.0, float(rot_attr), -100000.0, 100000.0)

    return {
        "OTIO_SCHEMA": "Effect.1",
        "metadata": {
            "Resolve_OTIO": {
                "Effect Name": "Transform",
                "Enabled": True,
                "Name": "变换",
                "Parameters": params,
                "Type": 2,
            }
        },
        "name": "",
        "effect_name": "Resolve Effect",
    }


def make_blend_effects(ab_el, c_start: Fraction, tl_fps: float) -> list[dict]:
    """Converts FCPXML <adjust-blend> into Resolve Video Faders (Type 36) and/or Composite (Type 1)."""
    out_effects = []
    base_pct = max(0.0, min(100.0, float(ab_el.get("amount", "1.0")) * 100.0))
    param_el = ab_el.find("param[@name='amount']")
    kfs_dict = {}
    start_val = base_pct

    if param_el is not None:
        fade_in = param_el.find("fadeIn")
        fade_out = param_el.find("fadeOut")
        fader_params = []
        for tag, pid in ((fade_in, "videoFaderIn"), (fade_out, "videoFaderOut")):
            if tag is not None:
                f_frames = int(round(float(frac(tag.get("duration")) * tl_fps)))
                if f_frames > 0:
                    fader_params.append({
                        "Default Parameter Value": 0.0,
                        "Key Frames": {},
                        "Parameter ID": pid,
                        "Parameter Value": float(f_frames),
                        "Variant Type": "Double",
                        "maxValue": 2147483647.0,
                        "minValue": 0.0,
                    })
        if fader_params:
            out_effects.append({
                "OTIO_SCHEMA": "Effect.1",
                "metadata": {
                    "Resolve_OTIO": {
                        "Effect Name": "Video Faders",
                        "Enabled": True,
                        "Name": "视频推子",
                        "Parameters": fader_params,
                        "Type": 36,
                    }
                },
                "name": "",
                "effect_name": "Resolve Effect",
            })

        kfa = param_el.find("keyframeAnimation")
        if kfa is not None:
            kfs = kfa.findall("keyframe")
            for kf in kfs:
                f_off = int(round(float((frac(kf.get("time")) - c_start) * tl_fps)))
                val = max(0.0, min(100.0, float(kf.get("value", "1.0")) * 100.0))
                kfs_dict[str(f_off)] = {"Value": val, "Variant Type": "Double"}
            if kfs:
                start_val = max(0.0, min(100.0, float(kfs[0].get("value", "1.0")) * 100.0))

    if kfs_dict or abs(base_pct - 100.0) >= 1e-3:
        out_effects.append({
            "OTIO_SCHEMA": "Effect.1",
            "metadata": {
                "Resolve_OTIO": {
                    "Effect Name": "Composite",
                    "Enabled": True,
                    "Name": "合成",
                    "Parameters": [
                        {
                            "Default Parameter Value": 100.0,
                            "Key Frames": kfs_dict,
                            "Parameter ID": "opacity",
                            "Parameter Value": float(start_val),
                            "Variant Type": "Double",
                            "maxValue": 100.0,
                            "minValue": 0.0,
                        }
                    ],
                    "Type": 1,
                }
            },
            "name": "",
            "effect_name": "Resolve Effect",
        })

    return out_effects


def make_retime_scaling_effect(frame_sampling: str | None) -> dict | None:
    """Maps FCPXML frameSampling (including ML optical-flow-frc) to Resolve Retime and Scaling (Type 22)."""
    if not frame_sampling or frame_sampling not in FRAME_SAMPLING_MAP:
        return None
    retime_proc, motion_est = FRAME_SAMPLING_MAP[frame_sampling]
    params = [
        {
            "Default Parameter Value": 0,
            "Parameter ID": "retime process",
            "Parameter Value": int(retime_proc),
            "Variant Type": "UInt",
        }
    ]
    if motion_est is not None:
        params.append({
            "Default Parameter Value": 0,
            "Parameter ID": "motion estimation mode",
            "Parameter Value": int(motion_est),
            "Variant Type": "UInt",
        })
    return {
        "OTIO_SCHEMA": "Effect.1",
        "metadata": {
            "Resolve_OTIO": {
                "Effect Name": "Retime and Scaling",
                "Enabled": True,
                "Name": "变速与缩放设置",
                "Parameters": params,
                "Type": 22,
            }
        },
        "name": "",
        "effect_name": "Resolve Effect",
    }


def make_transition_item(trans_el, cut_tl_s: Fraction, tl_fps: float, effects_res: dict | None = None) -> dict:
    """Converts FCPXML <transition> into Resolve Transition.1."""
    t_off_s = frac(trans_el.get("offset"))
    t_dur_s = frac(trans_el.get("duration"))
    in_f = max(0.0, float((cut_tl_s - t_off_s) * tl_fps))
    out_f = max(0.0, float((t_off_s + t_dur_s - cut_tl_s) * tl_fps))
    dur_i = max(1, int(round(in_f + out_f)))
    t_name = (trans_el.get("name") or "交叉叠化").strip()
    low_name = t_name.lower()
    t_eff = effects_res.get(trans_el.get("ref", "")) if effects_res else None
    t_uid = (t_eff.get("uid") or "").lower() if t_eff is not None else ""

    if ("flow" in t_uid) or ("光流" in t_name) or (low_name == "flow") or ("smooth" in low_name) or ("morph" in low_name):
        eff_name = "Morph Dissolve"
        disp_name = "平滑剪接"
        eff_type = 39
        res_tt = "Smooth Cut"
        otio_tt = "Custom_Transition"
    else:
        eff_name = "Cross Dissolve"
        disp_name = "交叉叠化"
        eff_type = 9
        res_tt = "Cross Dissolve"
        otio_tt = "SMPTE_Dissolve"

    return {
        "OTIO_SCHEMA": "Transition.1",
        "metadata": {
            "Resolve_OTIO": {
                "Effects": {
                    "Effect Name": eff_name,
                    "Enabled": True,
                    "Name": disp_name,
                    "Parameters": [
                        {
                            "Default Parameter Value": 0.0,
                            "Key Frames": {
                                "0": {"Value": 0.0, "Variant Type": "Double"},
                                str(dur_i): {"Value": 1.0, "Variant Type": "Double"},
                            },
                            "Parameter ID": "transitionCustomCurvesKeyframes",
                            "Parameter Value": 0.0,
                            "Variant Type": "Double",
                            "maxValue": 1.0,
                            "minValue": 0.0,
                        }
                    ],
                    "Type": eff_type,
                },
                "Transition Type": res_tt,
            }
        },
        "name": disp_name,
        "in_offset": make_rt(in_f, tl_fps),
        "out_offset": make_rt(out_f, tl_fps),
        "transition_type": otio_tt,
    }


def select_video_mc_source(el):
    mss = el.findall("mc-source")
    for src_mode in ("video", "all", None):
        for m in mss:
            if m.get("srcEnable") == src_mode:
                return m
    return mss[0] if mss else None


def _shift_kf_times(el_copy, shift: Fraction):
    for kf in el_copy.findall(".//keyframe"):
        if kf.get("time") is not None:
            kf.set("time", fmt_frac(frac(kf.get("time")) + shift))


def _resolve_start_attr(el, assets):
    if el.get("start") is not None:
        return frac(el.get("start"))
    ref = el.get("ref")
    if ref and ref in assets:
        return frac(assets[ref].get("start"))
    return Fraction(0)


def _find_primary_child(el):
    vid = el.find("video")
    if vid is not None:
        return vid
    return next(
        (c for c in el if c.tag in ("asset-clip", "clip", "mc-clip", "sync-clip", "video") and c.get("lane") is None),
        None,
    )


def flatten_fcpxml_element(el, assets, medias):
    """Normalizes <asset-clip>, <clip>, <sync-clip>, <video>, and <mc-clip> into a flat asset-clip."""
    if el.tag == "asset-clip":
        return copy.deepcopy(el)

    if el.tag == "video":
        ac = ET.Element("asset-clip")
        ac.set("ref", el.get("ref"))
        for attr in ("lane", "offset", "name", "duration", "format", "tcFormat", "enabled"):
            if el.get(attr) is not None:
                ac.set(attr, el.get(attr))
        ac.set("start", fmt_frac(_resolve_start_attr(el, assets)))
        for child in el:
            ac.append(copy.deepcopy(child))
        return ac

    if el.tag in ("clip", "sync-clip"):
        main_ch = _find_primary_child(el)
        if main_ch is None:
            return copy.deepcopy(el)
        m_off = frac(main_ch.get("offset"))
        flat_main = flatten_fcpxml_element(main_ch, assets, medias)
        wrap_start = frac(el.get("start")) if el.get("start") is not None else m_off
        m_start = frac(flat_main.get("start"))
        shift = m_start - m_off

        ac = ET.Element("asset-clip")
        ac.set("ref", flat_main.get("ref"))
        for attr in ("lane", "offset", "name", "duration", "format", "tcFormat", "enabled"):
            if el.get(attr) is not None:
                ac.set(attr, el.get(attr))
            elif flat_main.get(attr) is not None and attr in ("format", "tcFormat"):
                ac.set(attr, flat_main.get(attr))

        tm = el.find("timeMap")
        if tm is not None:
            ac.set("start", fmt_frac(wrap_start))
            new_tm = copy.deepcopy(tm)
            if shift != 0:
                for tp in new_tm.findall("timept"):
                    tp.set("value", fmt_frac(frac(tp.get("value")) + shift))
            ac.append(new_tm)
        elif flat_main.find("timeMap") is not None:
            ac.set("start", fmt_frac(wrap_start - m_off + frac(flat_main.get("start"))))
            ac.append(copy.deepcopy(flat_main.find("timeMap")))
        else:
            ac.set("start", fmt_frac(wrap_start + shift))

        for tag in ("adjust-transform", "adjust-blend", "conform-rate", "adjust-colorConform"):
            ch = el.find(tag)
            if ch is not None:
                c_copy = copy.deepcopy(ch)
                if tag in ("adjust-transform", "adjust-blend") and shift != 0 and tm is None:
                    _shift_kf_times(c_copy, shift)
                ac.append(c_copy)
            elif flat_main.find(tag) is not None:
                ac.append(copy.deepcopy(flat_main.find(tag)))

        for tag in ("metadata", "marker", "keyword"):
            for ch in el.findall(tag):
                ac.append(copy.deepcopy(ch))
        if ac.find("metadata") is None and flat_main.find("metadata") is not None:
            ac.append(copy.deepcopy(flat_main.find("metadata")))
        return ac

    if el.tag == "mc-clip":
        mc = medias[el.get("ref")].find("multicam")
        mc_tcStart = frac(mc.get("tcStart"))
        ms = select_video_mc_source(el)
        aid = ms.get("angleID") if ms is not None else None
        ang = next((a for a in mc.findall("mc-angle") if a.get("angleID") == aid), mc.find("mc-angle"))

        mc_start = frac(el.get("start"))
        tm = el.find("timeMap")
        target_mc_t = frac(str(TimeMapEvaluator(tm).eval(float(mc_start)))) if tm is not None else mc_start
        rel_in_mc = target_mc_t - mc_tcStart

        ang_clips = [c for c in ang if c.tag in ("asset-clip", "clip", "sync-clip")]
        ang_ac = ang_clips[0]
        for c in ang_clips:
            c_off = frac(c.get("offset"))
            c_dur = frac(c.get("duration"))
            if c_off <= rel_in_mc < c_off + c_dur:
                ang_ac = c
                break
        else:
            for c in ang_clips:
                c_off = frac(c.get("offset"))
                c_dur = frac(c.get("duration"))
                if c_off <= rel_in_mc <= c_off + c_dur:
                    ang_ac = c
                    break

        if ang_ac.tag in ("clip", "sync-clip"):
            ang_ac = flatten_fcpxml_element(ang_ac, assets, medias)

        ac_off = frac(ang_ac.get("offset"))
        ac_start = frac(ang_ac.get("start"))
        shift = ac_start - mc_tcStart - ac_off

        ac = ET.Element("asset-clip")
        ac.set("ref", ang_ac.get("ref"))
        for attr in ("lane", "offset", "name", "duration", "enabled"):
            if el.get(attr) is not None:
                ac.set(attr, el.get(attr))
        ac.set("tcFormat", ang_ac.get("tcFormat") or "NDF")

        if tm is not None:
            ac.set("start", fmt_frac(mc_start))
            new_tm = copy.deepcopy(tm)
            if shift != 0:
                for tp in new_tm.findall("timept"):
                    tp.set("value", fmt_frac(frac(tp.get("value")) + shift))
            ac.append(new_tm)
        else:
            ac.set("start", fmt_frac(mc_start + shift))

        seen_tf = False
        seen_ab = False
        if ms is not None:
            for child in ms:
                if child.tag in ("adjust-transform", "adjust-blend", "adjust-colorConform", "conform-rate"):
                    c_copy = copy.deepcopy(child)
                    if child.tag == "adjust-transform":
                        seen_tf = True
                        if shift != 0 and tm is None:
                            _shift_kf_times(c_copy, shift)
                    elif child.tag == "adjust-blend":
                        seen_ab = True
                        if shift != 0 and tm is None:
                            _shift_kf_times(c_copy, shift)
                    ac.append(c_copy)

        for child in el:
            if child.tag in ("keyword", "marker", "conform-rate"):
                ac.append(copy.deepcopy(child))
            elif child.tag == "adjust-transform" and not seen_tf:
                c_copy = copy.deepcopy(child)
                if shift != 0 and tm is None:
                    _shift_kf_times(c_copy, shift)
                ac.append(c_copy)
            elif child.tag == "adjust-blend" and not seen_ab:
                c_copy = copy.deepcopy(child)
                if shift != 0 and tm is None:
                    _shift_kf_times(c_copy, shift)
                ac.append(c_copy)

        for child in ang_ac:
            if child.tag == "metadata":
                ac.append(copy.deepcopy(child))
        return ac

    return copy.deepcopy(el)


def is_solid_generator_effect(eff_el) -> bool:
    if eff_el is None:
        return False
    uid = eff_el.get("uid", "")
    name = eff_el.get("name", "")
    return ("Solids.localized" in uid) or (name in ("自定", "Custom", "白色", "White"))


def _rgba_to_hex(color_str: str | None, default: str = "#ffffff") -> str:
    if not color_str:
        return default
    parts = color_str.split()
    if len(parts) < 3:
        return default
    try:
        rgb = [max(0, min(255, int(round(float(parts[i]) * 255.0)))) for i in range(3)]
        return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
    except ValueError:
        return default


def _extract_title_lines(title_el) -> list[dict]:
    """Extracts own formatted text runs from direct <text> children (never descending into nested titles)."""
    style_defs = {}
    for tsd in title_el.findall("./text-style-def"):
        tid = tsd.get("id")
        ts_def = tsd.find("text-style")
        if tid and ts_def is not None:
            style_defs[tid] = dict(ts_def.attrib)

    lines = []
    for txt_el in title_el.findall("./text"):
        runs = []
        if txt_el.text and txt_el.text.strip():
            runs.append((txt_el.text, {}))
        for ts in txt_el:
            if ts.tag == "text-style":
                st = dict(style_defs.get(ts.get("ref", ""), {}))
                st.update({k: v for k, v in ts.attrib.items() if k != "ref"})
                val = "".join(ts.itertext())
                if val:
                    runs.append((val, st))
                if ts.tail and ts.tail.strip():
                    runs.append((ts.tail, {}))
        joined = "".join(r[0] for r in runs).strip()
        if joined:
            lines.append({"text": joined, "runs": runs})
    return lines


def is_convertible_title(el, include_disabled: bool = False) -> bool:
    """True for convertible <title> items (excluding Widescreen Matte/timecode); optionally preserves enabled='0' bars."""
    if el.tag != "title":
        return False
    name = (el.get("name") or "").lower()
    if "alex4d" in name or "widescreen" in name or el.find("filter-video[@name='时间码']") is not None:
        return False
    if el.get("enabled", "1") == "0":
        return include_disabled
    return bool(_extract_title_lines(el))


def build_rich_text_clip(tl_off_f: float, raw_el, effects: list[dict], tl_fps: float, tl_width: int, tl_height: int, dur_f: float, enabled_flag: bool):
    """Converts FCPXML <title> into Resolve GeneratorReference.1 (Rich Text / 多信息文本)."""
    lines = _extract_title_lines(raw_el)
    plain_text = "\n".join(ln["text"] for ln in lines)

    align_param = raw_el.find("param[@name='对齐']")
    align_val = (align_param.get("value") if align_param is not None else "") or ""
    first_style = next((st for ln in lines for _, st in ln["runs"] if st), {})
    ts_align = (first_style.get("alignment") or "").lower()

    if "0" in align_val or "左" in align_val or ts_align == "left":
        html_align, anchor_idx = "left", 3
    elif "2" in align_val or "右" in align_val or ts_align == "right":
        html_align, anchor_idx = "right", 5
    else:
        html_align, anchor_idx = "center", 4

    pos_x, pos_y = 0.0, 0.0
    pos_param = raw_el.find("param[@name='位置']")
    if pos_param is not None and pos_param.get("value"):
        parts = pos_param.get("value").split()
        if len(parts) >= 2:
            try:
                pos_x, pos_y = float(parts[0]), float(parts[1])
            except ValueError:
                pass
    norm_x = 0.5 + (pos_x / float(tl_width or 1920))
    norm_y = 0.5 + (pos_y / float(tl_height or 1080))

    p_blocks = []
    stroke_color = "#000000"
    stroke_size = 0
    for ln in lines:
        spans = []
        for seg_txt, st in ln["runs"]:
            font_fam = st.get("font", "Helvetica").replace("'", "")
            try:
                f_size = max(8, int(round(float(st.get("fontSize", "50")))))
            except ValueError:
                f_size = 50
            f_col = _rgba_to_hex(st.get("fontColor"), "#ffffff")
            if st.get("strokeWidth"):
                try:
                    sw = abs(int(round(float(st["strokeWidth"]))))
                    if sw > stroke_size:
                        stroke_size = sw
                        stroke_color = _rgba_to_hex(st.get("strokeColor"), "#000000")
                except ValueError:
                    pass
            spans.append(
                f"<span style=\" font-family:'{html.escape(font_fam)}'; font-size:{f_size}pt; color:{f_col};\">{html.escape(seg_txt)}</span>"
            )
        p_blocks.append(
            f"<p align=\"{html_align}\" style=\" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px; line-height:0; -qt-line-type: line-distance;\">{''.join(spans)}</p>"
        )

    title_html = (
        "<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.0//EN\" \"http://www.w3.org/TR/REC-html40/strict.dtd\">\n"
        "<html><head><meta name=\"qrichtext\" content=\"1\" /><style type=\"text/css\">\n"
        "p, li { white-space: pre-wrap; }\n"
        "</style></head><body style=\" font-family:'.AppleSystemUIFont'; font-size:13pt; font-weight:400; font-style:normal;\">\n"
        + "\n".join(p_blocks)
        + "</body></html>"
    )

    rich_params = [
        {"Default Parameter Value": "Title", "Parameter ID": "rich text", "Parameter Value": plain_text, "Variant Type": "String"},
        {"Parameter ID": "title blob", "Title HTML": title_html},
        {"Default Parameter Value": 4, "Parameter ID": "anchor", "Parameter Value": anchor_idx, "Variant Type": "UInt"},
        {"Default Parameter Value": [0.5, 0.5], "Key Frames": {}, "Parameter ID": "position", "Parameter Value": [norm_x, norm_y], "Variant Type": "POINTF"},
        {"Default Parameter Value": 1.0, "Key Frames": {}, "Parameter ID": "transformationZoomX", "Parameter Value": 1.0, "Variant Type": "Double", "maxValue": 4.0, "minValue": 0.25},
        {"Default Parameter Value": 1.0, "Key Frames": {}, "Parameter ID": "transformationZoomY", "Parameter Value": 1.0, "Variant Type": "Double", "maxValue": 4.0, "minValue": 0.25},
        {"Default Parameter Value": True, "Parameter ID": "transformationZoomLink", "Parameter Value": True, "Variant Type": "Bool"},
        {"Default Parameter Value": 0.0, "Key Frames": {}, "Parameter ID": "transformationRotationAngle", "Parameter Value": 0.0, "Variant Type": "Double", "maxValue": 100000.0, "minValue": -100000.0},
    ]

    gen_effects = [
        {"Effect Name": "Rich Text", "Enabled": True, "Name": "多信息文本", "Parameters": rich_params, "Type": 24},
        {
            "Effect Name": "Stroke",
            "Enabled": stroke_size > 0,
            "Name": "描边",
            "Parameters": [
                {"Default Parameter Value": "#ffffff", "Parameter ID": "strokeColor", "Parameter Value": stroke_color, "Variant Type": "Color"},
                {"Default Parameter Value": 0, "Parameter ID": "strokeSize", "Parameter Value": stroke_size, "Variant Type": "Int", "maxValue": 16.0, "minValue": 0.0},
                {"Default Parameter Value": False, "Parameter ID": "strokeOutsideOnly", "Parameter Value": False, "Variant Type": "Bool"},
            ],
            "Type": 28,
        },
    ]

    clip_obj = {
        "OTIO_SCHEMA": "Clip.2",
        "metadata": {"Resolve_OTIO": {}},
        "name": (raw_el.get("name") or plain_text[:24] or "文本"),
        "source_range": make_tr(0.0, dur_f, tl_fps),
        "effects": effects,
        "markers": [],
        "enabled": enabled_flag,
        "media_references": {
            "DEFAULT_MEDIA": {
                "OTIO_SCHEMA": "GeneratorReference.1",
                "metadata": {"Resolve_OTIO": {"Generator Type": "Rich"}},
                "name": "文本",
                "available_range": None,
                "available_image_bounds": None,
                "generator_kind": "Rich",
                "parameters": {"Resolve_OTIO": gen_effects},
            }
        },
        "active_media_reference_key": "DEFAULT_MEDIA",
    }
    return clip_obj, tl_off_f, dur_f


def _has_video_picture(el, assets, effects, include_titles: bool = False, include_disabled_titles: bool = False) -> bool:
    if el.tag == "title":
        return include_titles and is_convertible_title(el, include_disabled=include_disabled_titles)
    if el.tag == "mc-clip":
        mss = el.findall("mc-source")
        return True if not mss else any(m.get("srcEnable", "all") in ("all", "video") for m in mss)
    if el.tag == "asset-clip":
        if el.get("srcEnable") == "audio":
            return False
        asset = assets.get(el.get("ref"))
        return asset is not None and asset.get("hasVideo", "0") == "1"
    if el.tag == "video":
        ref = el.get("ref")
        asset = assets.get(ref)
        if asset is not None:
            return asset.get("hasVideo", "0") == "1"
        eff = effects.get(ref)
        return is_solid_generator_effect(eff) or (eff is not None and el.find("adjust-blend") is not None)
    if el.tag in ("clip", "sync-clip"):
        if el.get("srcEnable") == "audio":
            return False
        main_ch = _find_primary_child(el)
        return main_ch is not None and _has_video_picture(main_ch, assets, effects, include_titles=False, include_disabled_titles=False)
    return False


def is_video_clip_element(el, container, assets, effects, include_titles: bool = False, include_disabled_titles: bool = False) -> bool:
    """Returns True if the FCPXML element is a standalone timeline video item (not an internal wrapper leaf)."""
    if container.tag in ("clip", "sync-clip") and el.get("lane") is None and el.tag in ("asset-clip", "clip", "mc-clip", "sync-clip", "video"):
        return False
    return _has_video_picture(el, assets, effects, include_titles=include_titles, include_disabled_titles=include_disabled_titles)


def collect_video_lanes(seq, spine, assets, effects, medias, include_titles: bool = False, include_disabled_titles: bool = False):
    """Collects all video clips (and optionally titles) plus visual transitions across spine, lanes, secondary storylines, and ref-clips."""
    lane_clips: dict[int, list[tuple[Fraction, ET.Element]]] = {}
    title_only_clips: list[tuple[Fraction, ET.Element]] = []
    lane_transitions: dict[int, list[tuple[Fraction, ET.Element, int | None, int | None]]] = {}
    seq_tc_s = frac(seq.get("tcStart"))
    seq_dur_s = frac(seq.get("duration"))
    spine_end_s = seq_tc_s + seq_dur_s

    def trim_el_copy(raw_el, clip_s: Fraction, clip_e: Fraction, sub_tl_s: Fraction, lane_val: int):
        new_dur = clip_e - clip_s
        el_c = copy.deepcopy(raw_el)
        el_c.set("duration", fmt_frac(new_dur))
        el_c.set("lane", str(lane_val))
        shift = clip_s - sub_tl_s
        if shift > 0:
            if el_c.get("start") is not None:
                el_c.set("start", fmt_frac(frac(el_c.get("start")) + shift))
            elif el_c.tag == "video":
                el_c.set("start", fmt_frac(_resolve_start_attr(el_c, assets) + shift))
            elif el_c.tag == "clip" and el_c.find("video") is not None:
                el_c.set("start", fmt_frac(frac(el_c.find("video").get("offset")) + shift))
        return el_c

    def walk(container, tl_base: Fraction, parent_start: Fraction, lane_override: int | None, clip_window: tuple[Fraction, Fraction] | None = None):
        nonlocal spine_end_s
        children = list(container)
        in_spine = (container is spine or container.tag == "spine")
        prev_vid_el = None

        for idx, ch in enumerate(children):
            if ch.tag == "transition":
                if not in_spine:
                    continue
                t_eff = effects.get(ch.get("ref", ""))
                if t_eff is not None and t_eff.get("uid") == "FFAudioTransition":
                    continue
                next_vid_el = None
                for k in range(idx + 1, len(children)):
                    cand = children[k]
                    if cand.tag == "transition":
                        continue
                    if is_video_clip_element(cand, container, assets, effects, include_titles=False):
                        next_vid_el = cand
                    break
                if prev_vid_el is not None or next_vid_el is not None:
                    tr_lane = 0 if container is spine else (lane_override if lane_override is not None else int(container.get("lane", "0")))
                    if prev_vid_el is not None:
                        p_off = frac(prev_vid_el.get("offset")) if container is spine else (tl_base + frac(prev_vid_el.get("offset")))
                        cut_tl_s = p_off + frac(prev_vid_el.get("duration"))
                    else:
                        cut_tl_s = tl_base + frac(next_vid_el.get("offset"))
                    tr_copy = copy.deepcopy(ch)
                    if container is not spine:
                        tr_copy.set("offset", fmt_frac(tl_base + frac(ch.get("offset"))))
                    lane_transitions.setdefault(tr_lane, []).append((
                        cut_tl_s,
                        tr_copy,
                        id(prev_vid_el) if prev_vid_el is not None else None,
                        id(next_vid_el) if next_vid_el is not None else None,
                    ))
                continue

            if container.tag in ("clip", "sync-clip") and ch.get("lane") is None and ch.tag in ("asset-clip", "clip", "mc-clip", "sync-clip", "video"):
                continue

            if container is spine:
                ch_tl = frac(ch.get("offset"))
                cur_lane = 0
                if ch.get("duration") is not None:
                    end_s = ch_tl + frac(ch.get("duration"))
                    if end_s > spine_end_s:
                        spine_end_s = end_s
            elif container.tag == "spine":
                ch_tl = tl_base + frac(ch.get("offset"))
                cur_lane = lane_override if lane_override is not None else int(ch.get("lane", "0"))
            else:
                ch_tl = tl_base + (frac(ch.get("offset")) - parent_start)
                cur_lane = int(ch.get("lane")) if ch.get("lane") is not None else (lane_override or 0)

            if ch.tag == "spine":
                sub_lane = int(ch.get("lane")) if ch.get("lane") is not None else (lane_override or 0)
                walk(ch, ch_tl, Fraction(0), sub_lane, clip_window)
                prev_vid_el = None
                continue

            if ch.tag == "ref-clip" and ch.get("srcEnable", "all") != "audio":
                m = medias.get(ch.get("ref"))
                sub_seq = m.find("sequence") if m is not None else None
                sub_sp = sub_seq.find("spine") if sub_seq is not None else None
                if sub_sp is not None:
                    ref_start_s = frac(ch.get("start")) if ch.get("start") is not None else frac(sub_seq.get("tcStart"))
                    ref_dur_s = frac(ch.get("duration"))
                    walk(sub_sp, ch_tl - ref_start_s, Fraction(0), cur_lane, (ch_tl, ch_tl + ref_dur_s))
                prev_vid_el = None
                continue

            if is_video_clip_element(ch, container, assets, effects, include_titles=include_titles, include_disabled_titles=include_disabled_titles):
                if clip_window is not None:
                    win_s, win_e = clip_window
                    ch_dur_s = frac(ch.get("duration"))
                    ov_s = max(ch_tl, win_s)
                    ov_e = min(ch_tl + ch_dur_s, win_e)
                    if ov_e > ov_s:
                        trimmed = trim_el_copy(ch, ov_s, ov_e, ch_tl, cur_lane)
                        if ch.tag == "title" and cur_lane == 0:
                            title_only_clips.append((ov_s, trimmed))
                        else:
                            lane_clips.setdefault(cur_lane, []).append((ov_s, trimmed))
                        prev_vid_el = trimmed if ch.tag != "title" else None
                    else:
                        prev_vid_el = None
                else:
                    # Keep V1 (lane 0) strictly for picture/gaps; route spine-level titles to an upper title track
                    if ch.tag == "title" and cur_lane == 0:
                        title_only_clips.append((ch_tl, ch))
                        prev_vid_el = None
                    else:
                        lane_clips.setdefault(cur_lane, []).append((ch_tl, ch))
                        if ch.tag != "title":
                            prev_vid_el = ch
            else:
                prev_vid_el = None

            ch_start = (
                frac(ch.get("start"))
                if ch.get("start") is not None
                else (_resolve_start_attr(ch, assets) if ch.tag == "video" else Fraction(0))
            )
            walk(ch, ch_tl, ch_start, cur_lane, None)

    walk(spine, seq_tc_s, Fraction(0), None, None)
    if title_only_clips:
        max_ln = max(lane_clips.keys()) if lane_clips else 0
        lane_clips[max(1, max_ln + 1)] = title_only_clips
    return lane_clips, lane_transitions, seq_tc_s, spine_end_s


def build_otio_clip(tl_off_f: float, raw_el, assets, effects_res, medias, formats, tl_fps: float, tl_width: int, tl_height: int, media_index, probe_cache):
    if raw_el.tag == "title":
        dur_s = frac(raw_el.get("duration"))
        dur_f = float(dur_s * tl_fps)
        c_start = frac(raw_el.get("start"))
        effects = []
        tf = raw_el.find("adjust-transform")
        if tf is not None:
            effects.append(make_transform_effect(tf, c_start, tl_fps, tl_width, tl_height))
        ab = raw_el.find("adjust-blend")
        if ab is not None:
            effects.extend(make_blend_effects(ab, c_start, tl_fps))
        enabled_flag = raw_el.get("enabled", "1") != "0"
        return build_rich_text_clip(tl_off_f, raw_el, effects, tl_fps, tl_width, tl_height, dur_f, enabled_flag)

    ac = flatten_fcpxml_element(raw_el, assets, medias)
    dur_s = frac(ac.get("duration"))
    dur_f = float(dur_s * tl_fps)
    c_start = frac(ac.get("start"))
    c_end = c_start + dur_s
    effects = []

    tf = ac.find("adjust-transform")
    if tf is not None:
        effects.append(make_transform_effect(tf, c_start, tl_fps, tl_width, tl_height))

    ab = ac.find("adjust-blend")
    if ab is not None:
        effects.extend(make_blend_effects(ab, c_start, tl_fps))

    enabled_flag = (raw_el.get("enabled", "1") != "0") and (ac.get("enabled", "1") != "0")

    aid = ac.get("ref")
    if aid not in assets and aid in effects_res:
        eff_res = effects_res[aid]
        gen_name = "纯色"
        clip_obj = {
            "OTIO_SCHEMA": "Clip.2",
            "metadata": {"Resolve_OTIO": {}},
            "name": gen_name,
            "source_range": make_tr(0.0, dur_f, tl_fps),
            "effects": effects,
            "markers": [],
            "enabled": enabled_flag,
            "media_references": {
                "DEFAULT_MEDIA": {
                    "OTIO_SCHEMA": "GeneratorReference.1",
                    "metadata": {"Resolve_OTIO": {"Generator Type": "Solid Color"}},
                    "name": gen_name,
                    "available_range": None,
                    "available_image_bounds": None,
                    "generator_kind": "Solid Color",
                    "parameters": {"Resolve_OTIO": []},
                }
            },
            "active_media_reference_key": "DEFAULT_MEDIA",
        }
        return clip_obj, tl_off_f, dur_f

    asset = assets[aid]
    aname = asset.get("name") or aid
    afmt = formats.get(asset.get("format"))

    # Resolve media file path & probe real fps/TC
    mrep = asset.find("media-rep")
    src_url = urllib.parse.unquote(mrep.get("src", "").replace("file://", "")) if mrep is not None else ""
    candidates = [c for c in media_index.get(aname.lower(), []) if not c.lower().endswith(".lrf")]
    fpath = candidates[0] if candidates else src_url
    pinfo = probe_media(fpath, probe_cache)

    a_dur_s = frac(asset.get("duration"))
    has_fmt_rate = afmt is not None and afmt.get("frameDuration") is not None
    is_still = (a_dur_s == 0 and not has_fmt_rate)

    if pinfo and not is_still:
        m_fps = pinfo["fps"]
        m_tc_f = float(pinfo["tc_frames"])
        m_dur_f = float(pinfo["dur_frames"])
    elif is_still:
        m_fps = tl_fps
        m_tc_f = 0.0
        m_dur_f = max(dur_f, tl_fps * 10.0)
    else:
        m_fps = float(Fraction(1) / frac(afmt.get("frameDuration"))) if has_fmt_rate else tl_fps
        m_tc_f = float(frac(asset.get("start")) * m_fps)
        m_dur_f = float(a_dur_s * m_fps) if a_dur_s > 0 else max(dur_f, tl_fps * 10.0)

    md_reel = ac.find("metadata/md[@key='com.apple.proapps.studio.reel']")
    reel = md_reel.get("value") if md_reel is not None else aname

    tm = ac.find("timeMap")
    cr = ac.find("conform-rate")
    has_auto_conform = (
        tm is None
        and cr is not None
        and cr.get("scaleEnabled", "1") != "0"
        and abs(m_fps - tl_fps) > 1e-3
    )

    def emit_time_effect_sec(kfs_sec: list, spd_ratio: float, sr_start_tl_f: float):
        effects.insert(0, {
            "OTIO_SCHEMA": "TimeEffect.1",
            "metadata": {
                "Resolve_OTIO": {
                    "Key Frames": kfs_sec,
                    "Speed Ratio": float(spd_ratio),
                }
            },
            "name": "",
            "effect_name": "",
        })
        return float(sr_start_tl_f)

    def apply_constant_speed(spd_ratio: float, src_in_tl_f: float, src_out_tl_f: float):
        ar_start_tl_f = m_tc_f * (tl_fps / m_fps)
        tgt_off = src_in_tl_f - ar_start_tl_f
        if spd_ratio > 0:
            n_cand = max(0, int(round(tgt_off / spd_ratio)))
            grid_tl = n_cand * spd_ratio
            same_tl = math.floor(grid_tl + 1e-6) == math.floor(tgt_off + 1e-6)
            same_nat = (m_fps <= tl_fps + 1e-3) or (
                math.floor(grid_tl * (m_fps / tl_fps) + 1e-6) == math.floor(tgt_off * (m_fps / tl_fps) + 1e-6)
            )
            if same_tl and same_nat and abs(grid_tl - tgt_off) <= 0.05:
                in_off = (n_cand + 0.001) * spd_ratio
                effects.insert(0, {
                    "OTIO_SCHEMA": "LinearTimeWarp.1",
                    "metadata": {},
                    "name": "",
                    "effect_name": "",
                    "time_scalar": float(spd_ratio),
                })
                return float(ar_start_tl_f + in_off)

        # Off-grid / non-positive constant speed: exact seconds-based 3-pt TimeEffect.1
        y0_s = (src_in_tl_f - ar_start_tl_f) / tl_fps
        y1_s = (src_out_tl_f - ar_start_tl_f) / tl_fps
        dur_s_f = dur_f / tl_fps
        kfs_sec = [
            [0.0, y0_s, False, 0.0, 0.0, 0.0, 0.0],
            [dur_s_f * 0.5, (y0_s + y1_s) * 0.5, False, 0.0, 0.0, 0.0, 0.0],
            [dur_s_f, y1_s, False, 0.0, 0.0, 0.0, 0.0],
        ]
        return emit_time_effect_sec(kfs_sec, spd_ratio, src_in_tl_f)

    if is_still:
        sr_start_f = 0.0
    elif tm is not None:
        tme = TimeMapEvaluator(tm)
        src_in_s = tme.eval(float(c_start))
        src_out_s = tme.eval(float(c_end))
        spd_ratio = (src_out_s - src_in_s) * tl_fps / dur_f

        if m_fps > tl_fps + 1e-3:
            src_in_native = float(math.floor(src_in_s * m_fps + 1e-6))
            src_out_native = snap_near_int(src_out_s * m_fps, tol=0.002)
        else:
            src_in_native = snap_near_int(src_in_s * m_fps, tol=0.002)
            src_out_native = snap_near_int(src_out_s * m_fps, tol=0.002)

        src_in_tl_f = src_in_native * (tl_fps / m_fps)
        src_out_tl_f = src_out_native * (tl_fps / m_fps)
        if m_fps <= tl_fps + 1e-3:
            spd_ratio = (src_out_tl_f - src_in_tl_f) / dur_f

        if tme.has_interior_curve(float(c_start), float(c_end)):
            ar_start_tl_f = m_tc_f * (tl_fps / m_fps)
            n_steps = max(1, int(round(dur_f)))
            kfs_sec = []
            for step in range(n_steps + 1):
                tl_rel = float(step) if step < n_steps else dur_f
                if step == 0:
                    v_tl_f = src_in_tl_f
                elif step == n_steps:
                    v_tl_f = src_out_tl_f
                else:
                    v_s = tme.eval(float(c_start) + tl_rel / tl_fps)
                    v_tl_f = v_s * tl_fps
                y_sec = (v_tl_f - ar_start_tl_f) / tl_fps
                kfs_sec.append([tl_rel / tl_fps, y_sec, False, 0.0, 0.0, 0.0, 0.0])

            sr_start_f = emit_time_effect_sec(kfs_sec, spd_ratio, src_in_tl_f)
        else:
            sr_start_f = apply_constant_speed(spd_ratio, src_in_tl_f, src_out_tl_f)
    elif has_auto_conform:
        spd_ratio = m_fps / tl_fps
        src_in_native = float(round(float(c_start) * m_fps))
        src_out_native = float(round(float(c_end) * m_fps))
        src_in_tl_f = src_in_native * (tl_fps / m_fps)
        src_out_tl_f = src_out_native * (tl_fps / m_fps)
        sr_start_f = apply_constant_speed(spd_ratio, src_in_tl_f, src_out_tl_f)
    else:
        ar_start_tl_f = m_tc_f * (tl_fps / m_fps)
        sr_start_f = ar_start_tl_f + float(math.floor(float(c_start) * tl_fps - ar_start_tl_f + 1e-6))

    fs_mode = (tm.get("frameSampling") if tm is not None else None) or (cr.get("frameSampling") if cr is not None else None)
    if (tm is not None or cr is not None) and fs_mode:
        rs_eff = make_retime_scaling_effect(fs_mode)
        if rs_eff is not None:
            effects.append(rs_eff)

    fname = os.path.basename(fpath) if fpath else aname
    clip_obj = {
        "OTIO_SCHEMA": "Clip.2",
        "metadata": {"Resolve_OTIO": {"Reel Number": reel}},
        "name": fname,
        "source_range": make_tr(sr_start_f, dur_f, tl_fps),
        "effects": effects,
        "markers": [],
        "enabled": enabled_flag,
        "media_references": {
            "DEFAULT_MEDIA": {
                "OTIO_SCHEMA": "ExternalReference.1",
                "metadata": {},
                "name": fname,
                "available_range": make_tr(m_tc_f, m_dur_f, m_fps),
                "available_image_bounds": None,
                "target_url": fpath,
            }
        },
        "active_media_reference_key": "DEFAULT_MEDIA",
    }
    return clip_obj, tl_off_f, dur_f


def pack_lane_into_tracks(events_with_raw, lane_trans, seq_tc_f: float, tl_fps: float, pad_end_f: float | None, assets, effects_res, medias, formats, tl_width, tl_height, media_index, probe_cache):
    """Packs clips into tracks (video clips first, titles second so video never shifts), inserting valid <transition> nodes cleanly."""
    events_sorted = sorted(events_with_raw, key=lambda x: (x[0], 1 if x[1].tag == "title" else 0))
    tracks_items: list[list[dict]] = [[]]
    tracks_raw_ids: list[list[int | None]] = [[]]
    track_cursors: list[float] = [seq_tc_f]

    # Index transitions by adjacent raw_el id pairs and start transitions
    trans_by_pair: dict[tuple[int | None, int | None], list[tuple[Fraction, ET.Element]]] = {}
    for cut_s, tr_el, pid, nid in lane_trans:
        trans_by_pair.setdefault((pid, nid), []).append((cut_s, tr_el))

    def maybe_insert_transition(t_idx: int, pid: int | None, nid: int | None):
        cands = trans_by_pair.get((pid, nid)) or (trans_by_pair.get((pid, None)) if pid is not None and nid is not None else None) or (trans_by_pair.get((None, nid)) if nid is not None else None)
        if not cands:
            return
        cut_s, tr_el = cands.pop(0)
        cur = track_cursors[t_idx]
        if abs(float(cut_s * tl_fps) - cur) <= 0.25:
            tracks_items[t_idx].append(make_transition_item(tr_el, cut_s, tl_fps, effects_res))
            tracks_raw_ids[t_idx].append(None)

    for tl_off_s, raw_el in events_sorted:
        tl_off_f = float(tl_off_s * tl_fps)
        clip_obj, _, dur_f = build_otio_clip(
            tl_off_f, raw_el, assets, effects_res, medias, formats, tl_fps, tl_width, tl_height, media_index, probe_cache
        )

        placed = False
        for t_idx in range(len(tracks_items)):
            cur = track_cursors[t_idx]
            if tl_off_f >= cur - 0.05:
                gap_f = tl_off_f - cur
                prev_raw_id = tracks_raw_ids[t_idx][-1] if tracks_raw_ids[t_idx] else None
                if gap_f > 1e-4:
                    maybe_insert_transition(t_idx, prev_raw_id, None)
                    tracks_items[t_idx].append(make_gap(gap_f, tl_fps))
                    tracks_raw_ids[t_idx].append(None)
                    track_cursors[t_idx] = tl_off_f
                    maybe_insert_transition(t_idx, None, id(raw_el))
                else:
                    maybe_insert_transition(t_idx, prev_raw_id, id(raw_el))
                    track_cursors[t_idx] = cur
                tracks_items[t_idx].append(clip_obj)
                tracks_raw_ids[t_idx].append(id(raw_el))
                track_cursors[t_idx] += dur_f
                placed = True
                break

        if not placed:
            new_track = []
            new_ids = []
            gap_f = tl_off_f - seq_tc_f
            if gap_f > 1e-4:
                new_track.append(make_gap(gap_f, tl_fps))
                new_ids.append(None)
            new_track.append(clip_obj)
            new_ids.append(id(raw_el))
            tracks_items.append(new_track)
            tracks_raw_ids.append(new_ids)
            track_cursors.append(tl_off_f + dur_f)

    if pad_end_f is not None and tracks_items:
        end_cur = track_cursors[0]
        prev_raw_id = tracks_raw_ids[0][-1] if tracks_raw_ids[0] else None
        if pad_end_f > end_cur + 1e-4:
            maybe_insert_transition(0, prev_raw_id, None)
            tracks_items[0].append(make_gap(pad_end_f - end_cur, tl_fps))
            track_cursors[0] = pad_end_f

    return tracks_items, track_cursors


def find_main_sequence(root, formats):
    proj = root.find(".//project")
    seq = (proj.find("sequence") if proj is not None else None) or root.find(".//sequence")
    seq_fmt = formats.get(seq.get("format"), {})
    fd_str = seq_fmt.get("frameDuration")
    if not fd_str:
        fd_str = next((f.get("frameDuration") for f in formats.values() if f.get("frameDuration")), "1/25s")
    tl_fps = float(Fraction(1) / frac(fd_str))
    tl_width = int(seq_fmt.get("width", 1920))
    tl_height = int(seq_fmt.get("height", 1080))
    return proj, seq, tl_fps, tl_width, tl_height


def _collect_audio_lanes(seq, spine, assets, medias):
    """Collects audio items across spine (lane 0 dialogue/embedded) and negative audio lanes (-1, -2, ...)."""
    audio_lanes: dict[int, list[tuple[Fraction, Fraction, Fraction, ET.Element, ET.Element]]] = {}
    seq_tc_s = frac(seq.get("tcStart"))

    def resolve_audio_leaf(el):
        if el.tag in ("asset-clip", "audio"):
            a = assets.get(el.get("ref"))
            if a is not None and a.get("hasAudio", "0") == "1":
                s = frac(el.get("audioStart") or el.get("start") or a.get("start"))
                return a, s
            return None, Fraction(0)
        if el.tag == "mc-clip":
            mc = medias[el.get("ref")].find("multicam")
            mc_tc = frac(mc.get("tcStart"))
            mss = el.findall("mc-source")
            ms = next((m for m in mss if m.get("srcEnable") == "audio"), None) or next((m for m in mss if m.get("srcEnable") in ("all", None)), None)
            aid = ms.get("angleID") if ms is not None else None
            ang = next((a for a in mc.findall("mc-angle") if a.get("angleID") == aid), mc.find("mc-angle"))
            a_ref_s = frac(el.get("audioStart") or el.get("start"))
            rel = a_ref_s - mc_tc
            ang_clips = [c for c in ang if c.tag in ("asset-clip", "clip", "sync-clip", "audio")]
            if not ang_clips:
                return None, Fraction(0)
            ang_ac = ang_clips[0]
            for c in ang_clips:
                c_off, c_dur = frac(c.get("offset")), frac(c.get("duration"))
                if c_off <= rel <= c_off + c_dur:
                    ang_ac = c
                    break
            leaf_a, leaf_s = resolve_audio_leaf(ang_ac)
            if leaf_a is None:
                return None, Fraction(0)
            shift = leaf_s - mc_tc - frac(ang_ac.get("offset"))
            return leaf_a, a_ref_s + shift
        if el.tag in ("clip", "sync-clip"):
            main_ch = next(
                (c for c in el if c.tag in ("asset-clip", "clip", "mc-clip", "sync-clip", "audio") and c.get("lane") is None),
                None,
            )
            if main_ch is None:
                return None, Fraction(0)
            leaf_a, leaf_s = resolve_audio_leaf(main_ch)
            if leaf_a is None:
                return None, Fraction(0)
            wrap_s = frac(el.get("audioStart") or el.get("start")) if (el.get("audioStart") or el.get("start")) else frac(main_ch.get("offset"))
            shift = leaf_s - frac(main_ch.get("offset"))
            return leaf_a, wrap_s + shift
        return None, Fraction(0)

    def walk_aud(container, tl_base: Fraction, parent_start: Fraction, lane_override: int | None, clip_window=None):
        for ch in list(container):
            if container.tag in ("clip", "sync-clip") and ch.get("lane") is None and ch.tag in ("asset-clip", "clip", "mc-clip", "sync-clip", "audio", "video"):
                continue
            if container is spine:
                ch_tl = frac(ch.get("offset"))
                cur_lane = 0
            elif container.tag == "spine":
                ch_tl = tl_base + frac(ch.get("offset"))
                cur_lane = lane_override if lane_override is not None else int(ch.get("lane", "0"))
            else:
                ch_tl = tl_base + (frac(ch.get("offset")) - parent_start)
                cur_lane = int(ch.get("lane")) if ch.get("lane") is not None else (lane_override or 0)

            if ch.tag == "spine":
                sub_lane = int(ch.get("lane")) if ch.get("lane") is not None else (lane_override or 0)
                walk_aud(ch, ch_tl, Fraction(0), sub_lane, clip_window)
                continue

            if ch.tag == "ref-clip" and ch.get("srcEnable", "all") != "video":
                m = medias.get(ch.get("ref"))
                sub_seq = m.find("sequence") if m is not None else None
                sub_sp = sub_seq.find("spine") if sub_seq is not None else None
                if sub_sp is not None:
                    ref_s = frac(ch.get("start")) if ch.get("start") is not None else frac(sub_seq.get("tcStart"))
                    ref_d = frac(ch.get("duration"))
                    walk_aud(sub_sp, ch_tl - ref_s, Fraction(0), cur_lane, (ch_tl, ch_tl + ref_d))
                continue

            if ch.tag in ("asset-clip", "audio", "mc-clip", "clip", "sync-clip") and ch.get("srcEnable", "all") != "video":
                a_el, a_src_s = resolve_audio_leaf(ch)
                if a_el is not None:
                    has_lj = (ch.get("audioStart") is not None and ch.get("start") is not None)
                    a_tl = ch_tl + (frac(ch.get("audioStart")) - frac(ch.get("start"))) if has_lj else ch_tl
                    a_dur = frac(ch.get("audioDuration") or ch.get("duration"))
                    if clip_window is not None:
                        win_s, win_e = clip_window
                        ov_s, ov_e = max(a_tl, win_s), min(a_tl + a_dur, win_e)
                        if ov_e > ov_s:
                            a_src_s = a_src_s + (ov_s - a_tl)
                            a_tl = ov_s
                            a_dur = ov_e - ov_s
                        else:
                            a_dur = Fraction(0)
                    if a_dur > 0:
                        target_ln = 0 if cur_lane >= 0 else cur_lane
                        audio_lanes.setdefault(target_ln, []).append((a_tl, a_src_s, a_dur, ch, a_el))

            ch_start = (
                frac(ch.get("start"))
                if ch.get("start") is not None
                else (_resolve_start_attr(ch, assets) if ch.tag == "video" else Fraction(0))
            )
            walk_aud(ch, ch_tl, ch_start, cur_lane, None)

    walk_aud(spine, seq_tc_s, Fraction(0), None, None)
    return audio_lanes


def _build_audio_tracks(audio_lanes, formats, seq_tc_f: float, tl_fps: float, media_index: dict[str, list[str]]) -> list[dict]:
    """Packs collected audio lanes into non-overlapping Resolve OTIO Audio tracks."""
    ordered_keys = ([0] if 0 in audio_lanes else []) + sorted((k for k in audio_lanes if k != 0), reverse=True)
    tracks: list[dict] = []
    aud_num = 0

    for ln in ordered_keys:
        evs = sorted(audio_lanes[ln], key=lambda x: x[0])
        sub_lists: list[list[dict]] = [[]]
        cursors: list[float] = [seq_tc_f]

        for a_tl_s, a_src_s, a_dur_s, raw_el, asset_el in evs:
            tl_off_f = float(a_tl_s * tl_fps)
            dur_f = max(1.0, float(a_dur_s * tl_fps))
            aname = asset_el.get("name") or asset_el.get("id") or "audio"
            mrep = asset_el.find("media-rep")
            src_url = urllib.parse.unquote(mrep.get("src", "").replace("file://", "")) if mrep is not None else ""
            cands = [c for c in media_index.get(aname.lower(), []) if not c.lower().endswith(".lrf")]
            fpath = cands[0] if cands else src_url
            fname = os.path.basename(fpath) if fpath else aname

            afmt = formats.get(asset_el.get("format"))
            has_fmt_rate = afmt is not None and afmt.get("frameDuration") is not None
            m_fps = float(Fraction(1) / frac(afmt.get("frameDuration"))) if has_fmt_rate else tl_fps
            m_tc_f = float(frac(asset_el.get("start")) * m_fps)
            a_tot_s = frac(asset_el.get("duration"))
            m_dur_f = float(a_tot_s * m_fps) if a_tot_s > 0 else max(dur_f, tl_fps * 10.0)
            sr_start_f = float(a_src_s * tl_fps)
            enabled_flag = raw_el.get("enabled", "1") != "0"

            aud_clip = {
                "OTIO_SCHEMA": "Clip.2",
                "metadata": {
                    "Resolve_OTIO": {
                        "Channels": [
                            {"Source Channel ID": 0, "Source Track ID": 0},
                            {"Source Channel ID": 1, "Source Track ID": 0},
                        ],
                    }
                },
                "name": fname,
                "source_range": make_tr(sr_start_f, dur_f, tl_fps),
                "effects": [],
                "markers": [],
                "enabled": enabled_flag,
                "media_references": {
                    "DEFAULT_MEDIA": {
                        "OTIO_SCHEMA": "ExternalReference.1",
                        "metadata": {},
                        "name": fname,
                        "available_range": make_tr(m_tc_f, m_dur_f, m_fps),
                        "available_image_bounds": None,
                        "target_url": fpath,
                    }
                },
                "active_media_reference_key": "DEFAULT_MEDIA",
            }

            placed = False
            for idx in range(len(sub_lists)):
                cur = cursors[idx]
                if tl_off_f >= cur - 0.05:
                    gap_f = tl_off_f - cur
                    if gap_f > 1e-4:
                        sub_lists[idx].append(make_gap(gap_f, tl_fps))
                        cursors[idx] = tl_off_f
                    sub_lists[idx].append(aud_clip)
                    cursors[idx] += dur_f
                    placed = True
                    break
            if not placed:
                new_list = []
                if tl_off_f - seq_tc_f > 1e-4:
                    new_list.append(make_gap(tl_off_f - seq_tc_f, tl_fps))
                new_list.append(aud_clip)
                sub_lists.append(new_list)
                cursors.append(tl_off_f + dur_f)

        for children in sub_lists:
            if not children:
                continue
            aud_num += 1
            tracks.append({
                "OTIO_SCHEMA": "Track.1",
                "metadata": {"Resolve_OTIO": {"Audio Type": "Stereo", "Locked": False, "SoloOn": False}},
                "name": f"音频 {aud_num}",
                "source_range": None,
                "effects": [],
                "markers": [],
                "enabled": True,
                "children": children,
                "kind": "Audio",
            })
    return tracks


def convert_fcpxml_to_otio(
    input_path: str,
    output_path: str,
    media_root: str | None = None,
    include_titles: bool = True,
    include_disabled_titles: bool = False,
    strip_audio: bool = True,
):
    fcpxml_file = os.path.join(input_path, "Info.fcpxml") if os.path.isdir(input_path) else input_path
    root = ET.parse(fcpxml_file).getroot()

    formats = {f.get("id"): f for f in root.findall("./resources/format")}
    assets = {a.get("id"): a for a in root.findall("./resources/asset")}
    effects_res = {e.get("id"): e for e in root.findall("./resources/effect")}
    medias = {m.get("id"): m for m in root.findall("./resources/media")}

    proj, seq, tl_fps, tl_width, tl_height = find_main_sequence(root, formats)
    tl_name = (proj.get("name") if proj is not None else "Timeline") + "_扁平化"

    media_index = find_media_index(media_root)
    probe_cache = {}

    spine = seq.find("spine")
    lane_clips, lane_transitions, seq_tc_s, spine_end_s = collect_video_lanes(
        seq, spine, assets, effects_res, medias,
        include_titles=include_titles, include_disabled_titles=include_disabled_titles,
    )
    seq_tc_f = snap_near_int(float(seq_tc_s * tl_fps), tol=0.005)
    spine_end_f = snap_near_int(float(spine_end_s * tl_fps), tol=0.005)

    sorted_lanes = sorted(lane_clips.keys())
    if not sorted_lanes:
        sorted_lanes = [0]
        lane_clips[0] = []
    elif 0 not in lane_clips and len(sorted_lanes) > 1:
        sorted_lanes = [0] + sorted_lanes
        lane_clips[0] = []

    otio_tracks = []
    track_num = 0
    total_items = 0
    v1_end_f = spine_end_f

    for idx_lane, ln in enumerate(sorted_lanes):
        pad_end = spine_end_f if idx_lane == 0 else None
        packed_list, cursors = pack_lane_into_tracks(
            lane_clips[ln], lane_transitions.get(ln, []), seq_tc_f, tl_fps, pad_end,
            assets, effects_res, medias, formats, tl_width, tl_height, media_index, probe_cache,
        )
        for sub_idx, children in enumerate(packed_list):
            if idx_lane > 0 and not children:
                continue
            track_num += 1
            total_items += len(children)
            if track_num == 1:
                v1_end_f = cursors[sub_idx] - seq_tc_f
            otio_tracks.append({
                "OTIO_SCHEMA": "Track.1",
                "metadata": {"Resolve_OTIO": {"Locked": False}},
                "name": f"视频 {track_num}",
                "source_range": None,
                "effects": [],
                "markers": [],
                "enabled": True,
                "children": children,
                "kind": "Video",
            })

    if not strip_audio:
        audio_lanes = _collect_audio_lanes(seq, spine, assets, medias)
        audio_tracks = _build_audio_tracks(audio_lanes, formats, seq_tc_f, tl_fps, media_index)
        for atr in audio_tracks:
            total_items += len(atr["children"])
        otio_tracks.extend(audio_tracks)

    # Anchor leading blank space with a disabled Solid Color clip on V1 so Resolve/copy-paste cannot drop opening gaps
    video_tracks = [t for t in otio_tracks if t.get("kind") == "Video"]
    if video_tracks:
        def _leading_gap_dur(tr: dict) -> float:
            ch = tr.get("children", [])
            if ch and ch[0].get("OTIO_SCHEMA") == "Gap.1":
                return snap_near_int(ch[0]["source_range"]["duration"]["value"], tol=0.005)
            return 0.0

        common_lead_f = min(_leading_gap_dur(t) for t in video_tracks)
        if common_lead_f > 1e-4:
            v1_ch = video_tracks[0]["children"]
            v1_lead = _leading_gap_dur(video_tracks[0])
            anchor = make_leading_blank_clip(common_lead_f, tl_fps)
            rem = snap_near_int(v1_lead - common_lead_f, tol=0.005)
            if rem > 1e-4:
                v1_ch[0:1] = [anchor, make_gap(rem, tl_fps)]
                total_items += 1
            else:
                v1_ch[0] = anchor

    timeline = {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {"Resolve_OTIO": {"Resolve OTIO Meta Version": "1.0"}},
        "name": tl_name,
        "global_start_time": make_rt(seq_tc_f, tl_fps),
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "metadata": {},
            "name": "",
            "source_range": None,
            "effects": [],
            "markers": [],
            "enabled": True,
            "children": otio_tracks,
        },
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(timeline, f, indent=4, ensure_ascii=False)
    return total_items, v1_end_f, otio_tracks


def build_conversion_report(
    input_path: str,
    output_path: str,
    include_titles: bool = True,
    include_disabled_titles: bool = False,
) -> dict:
    fcpxml_file = os.path.join(input_path, "Info.fcpxml") if os.path.isdir(input_path) else input_path
    root = ET.parse(fcpxml_file).getroot()
    formats = {f.get("id"): f for f in root.findall("./resources/format")}
    assets = {a.get("id"): a for a in root.findall("./resources/asset")}
    effects_res = {e.get("id"): e for e in root.findall("./resources/effect")}
    medias = {m.get("id"): m for m in root.findall("./resources/media")}
    _, seq, tl_fps, tl_width, tl_height = find_main_sequence(root, formats)

    spine = seq.find("spine")
    lane_clips, _, _, _ = collect_video_lanes(
        seq, spine, assets, effects_res, medias,
        include_titles=include_titles, include_disabled_titles=include_disabled_titles,
    )
    all_raw = [el for evs in lane_clips.values() for _, el in evs]
    mc_count = sum(1 for el in all_raw if el.tag == "mc-clip")
    compound_clip_count = sum(1 for el in all_raw if el.tag in ("clip", "sync-clip"))

    with open(output_path, "r", encoding="utf-8") as f:
        otio = json.load(f)

    tracks = [t for t in otio["tracks"]["children"] if t.get("kind") == "Video"]
    audio_tracks = [t for t in otio["tracks"]["children"] if t.get("kind") == "Audio"]
    total_items = sum(len(t.get("children", [])) for t in tracks)
    gaps = [c for t in tracks for c in t.get("children", []) if c.get("OTIO_SCHEMA") == "Gap.1"]
    transitions = [c for t in tracks for c in t.get("children", []) if c.get("OTIO_SCHEMA") == "Transition.1"]
    smooth_cut_count = sum(
        1 for tr in transitions
        if tr.get("metadata", {}).get("Resolve_OTIO", {}).get("Transition Type") == "Smooth Cut"
    )
    nested_stacks = [c for t in tracks for c in t.get("children", []) if c.get("OTIO_SCHEMA") == "Stack.1"]

    leading_gap_frames = 0.0
    if tracks:
        def _tr_lead(tr: dict) -> float:
            ch = tr.get("children", [])
            if ch and (ch[0].get("name") == LEADING_GAP_PLACEHOLDER_NAME or ch[0].get("OTIO_SCHEMA") == "Gap.1"):
                return ch[0].get("source_range", {}).get("duration", {}).get("value", 0.0)
            return 0.0
        leading_gap_frames = min(_tr_lead(t) for t in tracks)

    clips_with_track = [
        (t_idx + 1, c)
        for t_idx, t in enumerate(tracks)
        for c in t.get("children", [])
        if c.get("OTIO_SCHEMA") == "Clip.2" and c.get("name") != LEADING_GAP_PLACEHOLDER_NAME
    ]

    reel_ok = sum(
        1 for _, c in clips_with_track
        if c.get("metadata", {}).get("Resolve_OTIO", {}).get("Reel Number")
        or (c.get("media_references", {}).get("DEFAULT_MEDIA", {}).get("OTIO_SCHEMA") == "GeneratorReference.1")
    )
    linear_speed = 0
    ramp_speed = 0
    transform_count = 0
    composite_count = 0
    optical_flow_count = 0
    title_count = 0
    disabled_title_count = 0
    media_exists_count = 0
    clip_rows = []

    for idx, (v_track_num, c) in enumerate(clips_with_track, 1):
        effects = c.get("effects", [])
        speed_label = "100%"
        has_tf = False
        for eff in effects:
            schema = eff.get("OTIO_SCHEMA")
            if schema == "LinearTimeWarp.1":
                linear_speed += 1
                ratio = eff.get("time_scalar", 1.0)
                speed_label = f"{ratio * 100:.1f}%"
            elif schema == "TimeEffect.1":
                ramp_speed += 1
                ratio = eff.get("metadata", {}).get("Resolve_OTIO", {}).get("Speed Ratio", 1.0)
                speed_label = f"曲线变速 (~{ratio * 100:.1f}%)"
            elif schema == "Effect.1":
                ro = eff.get("metadata", {}).get("Resolve_OTIO", {})
                ename = ro.get("Effect Name", "")
                if ename == "Transform":
                    has_tf = True
                    transform_count += 1
                elif ename in ("Composite", "Video Faders"):
                    composite_count += 1
                elif ename == "Retime and Scaling":
                    for pm in ro.get("Parameters", []):
                        if pm.get("Parameter ID") == "retime process" and pm.get("Parameter Value") == 3:
                            optical_flow_count += 1

        def_mr = c.get("media_references", {}).get("DEFAULT_MEDIA", {})
        is_gen = def_mr.get("OTIO_SCHEMA") == "GeneratorReference.1"
        gen_kind = def_mr.get("generator_kind") if is_gen else None
        if gen_kind == "Rich":
            title_count += 1
            if not c.get("enabled", True):
                disabled_title_count += 1
        target_url = def_mr.get("target_url", "")
        media_found = is_gen or bool(target_url and os.path.exists(target_url))
        if media_found:
            media_exists_count += 1

        sr = c.get("source_range", {})
        st_f = sr.get("start_time", {}).get("value", 0.0)
        du_f = sr.get("duration", {}).get("value", 0.0)
        reel = (
            c.get("metadata", {}).get("Resolve_OTIO", {}).get("Reel Number", "")
            or ("Rich Text" if gen_kind == "Rich" else ("Solid Color" if is_gen else ""))
        )

        clip_rows.append({
            "index": idx,
            "track": f"V{v_track_num}",
            "name": c.get("name", ""),
            "reel": reel,
            "startFrame": round(st_f, 4),
            "durationFrames": round(du_f, 2),
            "speed": speed_label,
            "hasTransform": has_tf,
            "mediaFound": media_found,
        })

    return {
        "timelineName": otio.get("name", ""),
        "fps": round(tl_fps, 4),
        "width": tl_width,
        "height": tl_height,
        "trackCount": len(tracks),
        "audioTrackCount": len(audio_tracks),
        "totalItems": total_items,
        "clipCount": len(clips_with_track),
        "titleCount": title_count,
        "disabledTitleCount": disabled_title_count,
        "leadingGapFrames": round(leading_gap_frames, 2),
        "gapCount": len(gaps),
        "transitionCount": len(transitions),
        "smoothCutCount": smooth_cut_count,
        "opticalFlowCount": optical_flow_count,
        "compositeCount": composite_count,
        "nestedStackCount": len(nested_stacks),
        "mcFlattenedCount": mc_count,
        "compoundUnwrappedCount": compound_clip_count,
        "linearSpeedCount": linear_speed,
        "rampSpeedCount": ramp_speed,
        "transformCount": transform_count,
        "reelOkCount": reel_ok,
        "mediaFoundCount": media_exists_count,
        "outputPath": output_path,
        "clips": clip_rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert FCPXML/FCPXMLD to DaVinci Resolve OTIO")
    parser.add_argument("input", help="Path to .fcpxmld or .fcpxml")
    parser.add_argument("output", help="Output .otio path")
    parser.add_argument("--media-root", help="Optional root folder of original camera files", default=None)
    parser.add_argument("--include-titles", dest="include_titles", action="store_true", default=True, help="Convert FCPXML <title> items to Resolve Rich Text on video tracks (default)")
    parser.add_argument("--no-titles", dest="include_titles", action="store_false", help="Omit FCPXML <title> items")
    parser.add_argument("--include-disabled-titles", dest="include_disabled_titles", action="store_true", default=False, help="Also preserve disabled (enabled='0') <title> bars")
    parser.add_argument("--no-disabled-titles", dest="include_disabled_titles", action="store_false", help="Omit disabled (enabled='0') <title> bars (default)")
    parser.add_argument("--strip-audio", dest="strip_audio", action="store_true", default=True, help="Delete audio tracks so only video tracks remain (default)")
    parser.add_argument("--keep-audio", dest="strip_audio", action="store_false", help="Preserve audio tracks alongside video tracks")
    parser.add_argument("--json-report", action="store_true", help="Print JSON summary report for GUI integration")
    args = parser.parse_args()
    n_items, total_f, _ = convert_fcpxml_to_otio(
        args.input,
        args.output,
        args.media_root,
        include_titles=args.include_titles,
        include_disabled_titles=args.include_disabled_titles,
        strip_audio=args.strip_audio,
    )
    if args.json_report:
        report = build_conversion_report(
            args.input,
            args.output,
            include_titles=args.include_titles,
            include_disabled_titles=args.include_disabled_titles,
        )
        report["totalFrames"] = round(total_f, 2)
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"Generated {args.output}: {n_items} items, {total_f} frames")
