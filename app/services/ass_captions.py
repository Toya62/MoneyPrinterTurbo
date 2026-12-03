import os
import re
import shutil
import subprocess
from pathlib import Path
from loguru import logger


def _parse_srt_ts(ts: str) -> float:
    h, m, rest = ts.strip().split(":")
    s, ms = rest.replace(".", ",").split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _fmt_ass_ts(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc_ass(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _font_display_name(font_name: str) -> str:
    stem = Path(font_name or "BeVietnamPro-Bold.ttf").stem
    mapping = {
        "BeVietnamPro-Bold": "Be Vietnam Pro Bold",
        "BeVietnamPro-Medium": "Be Vietnam Pro Medium",
        "Charm-Bold": "Charm Bold",
        "Charm-Regular": "Charm",
        "Kohinoor": "Kohinoor Devanagari Bold",
    }
    return mapping.get(stem, stem)


def _alignment_and_margin(params) -> tuple[int, int]:
    pos = getattr(params, "subtitle_position", "two_thirds_bottom")
    if pos == "top":
        return 8, 160
    if pos == "center":
        return 5, 0
    if pos == "two_thirds_bottom":
        return 2, 480
    if pos == "custom":
        pct = float(getattr(params, "custom_position", 70.0) or 70.0)
        margin_v = max(80, int(1920 * (100.0 - pct) / 100.0))
        return 2, margin_v
    # bottom default (safe above TikTok/Shorts UI)
    return 2, 280


def build_three_word_ass(srt_file: str, ass_file: str, params) -> str:
    """Convert word-level SRT into 3-word / 18-char ASS with yellow active-word highlight."""
    srt_text = Path(srt_file).read_text(encoding="utf-8")
    raw_words: list[list] = []
    for block in re.split(r"\n\s*\n", srt_text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        start_s, end_s = [x.strip() for x in lines[1].split("-->", 1)]
        txt = " ".join(lines[2:]).strip()
        if txt:
            raw_words.append([_parse_srt_ts(start_s), _parse_srt_ts(end_s), txt])

    merged: list[list] = []
    for w in raw_words:
        if merged and (re.fullmatch(r"[.,!?;:%)\]]+", w[2]) or re.match(r"^,\d+", w[2])):
            merged[-1][1] = max(merged[-1][1], w[1])
            merged[-1][2] += w[2]
        else:
            merged.append(w)

    chunks, cur, chars = [], [], 0
    for w in merged:
        add = len(w[2]) + (1 if cur else 0)
        if cur and (len(cur) >= 3 or chars + add > 18):
            chunks.append(cur)
            cur, chars = [w], len(w[2])
        else:
            cur.append(w)
            chars += add
    if cur:
        chunks.append(cur)

    font_display = _font_display_name(getattr(params, "font_name", "BeVietnamPro-Bold.ttf"))
    font_size = max(72, int(getattr(params, "font_size", 80) or 80))
    align, margin_v = _alignment_and_margin(params)

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_display},{font_size},&H00FFFFFF,&H000000FF,"
        f"&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,5,2,{align},70,70,{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events = []
    for chunk in chunks:
        for idx, active in enumerate(chunk):
            start = active[0]
            end = chunk[idx + 1][0] if idx + 1 < len(chunk) else active[1]
            if end <= start:
                end = start + 0.08
            parts = []
            for j, item in enumerate(chunk):
                tok = _esc_ass(item[2])
                if j == idx:
                    parts.append(r"{\c&H0000FFFF&}" + tok + r"{\c&H00FFFFFF&}")
                else:
                    parts.append(tok)
            events.append(
                f"Dialogue: 0,{_fmt_ass_ts(start)},{_fmt_ass_ts(end)},Default,,0,0,0,,{' '.join(parts)}"
            )

    Path(ass_file).write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_file


def _find_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    autoclip_ffmpeg = "/Applications/AutoClip Desktop.app/Contents/Resources/resources/ffmpeg/ffmpeg"
    if os.path.exists(autoclip_ffmpeg):
        return autoclip_ffmpeg
    raise FileNotFoundError("ffmpeg binary not found for ASS subtitle burn")


def burn_three_word_ass(video_file: str, srt_file: str, params) -> None:
    """Burn 3-word yellow-highlight ASS subtitles onto rendered MP4 atomically."""
    video_path = Path(video_file)
    ass_path = video_path.with_name(f"{video_path.stem}-3words.ass")
    tmp_out = video_path.with_name(f"{video_path.stem}-ass-tmp{video_path.suffix}")
    fonts_dir = Path(__file__).resolve().parents[2] / "resource" / "fonts"

    build_three_word_ass(srt_file=srt_file, ass_file=str(ass_path), params=params)
    ffmpeg = _find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path),
        "-vf",
        f"ass={ass_path}:fontsdir={fonts_dir}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        str(tmp_out),
    ]
    logger.info(f"burning 3-word ASS captions with {ffmpeg}")
    subprocess.run(cmd, check=True)
    os.replace(tmp_out, video_path)
