#!/usr/bin/env python3
"""给官方资料库文章逐句生成朗读音频，并回写 sentences[].audio。

  python3 tools/gen_audio.py --book chinese-classics/journey-to-the-west --all
  python3 tools/gen_audio.py --book chinese-classics/journey-to-the-west --range ep001-ep010
  python3 tools/gen_audio.py docs/library/chinese-classics/journey-to-the-west/ep001.json
  # 追加 --force 重做，--style B 换风格，--bitrate 24k 调码率
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

API_URL = "https://api.xiaomimimo.com/v1/chat/completions"
MODEL = "mimo-v2.5-tts"
VOICE = "Mia"
STYLES = {
    "A": ("Warm, clear English storyteller narrating a classic novel for English learners. "
          "Natural narrative pacing, expressive but not theatrical, precise articulation."),
    "B": ("Clear, natural English narrator for English learners. "
          "Calm, warm, moderate pace, precise articulation."),
}
DOCS = Path(__file__).resolve().parent.parent / "docs"
RETRIES = 3
TIMEOUT = 180
# 各集 pronunciation 表没覆盖到的核心人名，兜底读音（表里有的优先用表）
GLOBAL_PRON = {
    "wukong": "woo kong",
    "bajie": "bah-jyeh",
    "wujing": "woo-jing",
    "guanyin": "gwan-yin",
    "tang": "tahng",
    "laozi": "low-zuh",
    "erlang": "er-lahng",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def apply_pron(text: str, table: dict) -> str:
    """与阅读器同规则：整词、忽略大小写、长词优先。"""
    if not table:
        return text
    keys = sorted(table, key=len, reverse=True)
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in keys) + r")\b", re.IGNORECASE)
    lookup = {k.lower(): v for k, v in table.items()}
    return pattern.sub(lambda m: lookup[m.group(0).lower()], text)


def synth(text: str, api_key: str, voice: str, style: str) -> bytes:
    body = {
        "model": MODEL,
        "messages": [
            {"role": "user", "content": style},
            {"role": "assistant", "content": text},
        ],
        "audio": {"format": "wav", "voice": voice},
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return base64.b64decode(data["choices"][0]["message"]["audio"]["data"])


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out)


def _trim_bounds(wav_path: Path) -> tuple[float, float]:
    """用 silencedetect 找首尾静音边界，返回 (start, end)，各留 50 ms 自然停顿。"""
    dur = _duration(wav_path)
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(wav_path),
         "-af", "silencedetect=noise=-50dB:d=0.1", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", proc.stderr)]
    start, end = 0.0, dur
    if starts and starts[0] <= 0.05 and ends:
        start = ends[0]
    if starts and len(starts) > len(ends):
        end = starts[-1]              # 结尾静音没有 silence_end
    elif ends and ends[-1] >= dur - 0.05:
        end = starts[-1] if starts else 0.0
    start = max(0.0, start - 0.05)
    end = min(dur, end + 0.05)
    if end - start < 0.3:             # 异常：整段被判为静音，退回原样
        return 0.0, dur
    return start, end


def to_mp3(wav: bytes, out: Path, bitrate: str) -> None:
    wav_path = out.with_suffix(".src.wav")
    wav_path.write_bytes(wav)
    tmp = out.with_suffix(".tmp.mp3")
    try:
        start, end = _trim_bounds(wav_path)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                "-i", str(wav_path),
                "-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-b:a", bitrate,
                str(tmp),
            ],
            check=True,
        )
        tmp.replace(out)
    finally:
        wav_path.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


def make_one(article: dict, idx: int, api_key: str, voice: str, bitrate: str,
             force: bool, style: str) -> str:
    rel = f"audio/{article['stem']}/{idx + 1:03d}.mp3"
    out = article["path"].parent / rel
    sent = article["sentences"][idx]
    if not force and out.exists():
        if sent.get("audio") != rel:
            sent["audio"] = rel
        return "skip"
    text = apply_pron(sent["en"], article["pron"])
    last_err = None
    for attempt in range(1, RETRIES + 1):
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            to_mp3(synth(text, api_key, voice, style), out, bitrate)
            sent["audio"] = rel
            return "ok"
        except (urllib.error.URLError, urllib.error.HTTPError, KeyError, ValueError, OSError,
                subprocess.CalledProcessError) as exc:  # noqa: BLE001
            last_err = exc
            wait = 2 ** attempt
            log(f"  ! {article['stem']} #{idx + 1} 第 {attempt} 次失败：{exc}，{wait}s 后重试")
            time.sleep(wait)
    log(f"  x {article['stem']} #{idx + 1} 放弃：{last_err}")
    return "fail"


def load_article(path: Path) -> dict | None:
    text = path.read_bytes().decode("utf-8")
    data = json.loads(text)
    sentences = data.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        log(f"skip {path}: 没有 sentences")
        return None
    pron = dict(GLOBAL_PRON)
    pron.update({k.lower(): v for k, v in (data.get("pronunciation") or {}).items()})
    return {
        "path": path,
        "stem": path.stem,
        "sentences": sentences,
        "pron": pron,
        "text": text,
        "nl": "\r\n" if "\r\n" in text else "\n",
    }


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    at = text.find('"sentences"')
    if at < 0:
        raise ValueError("找不到 sentences")
    start = text.find("[", at)
    spans: list[tuple[int, int]] = []
    depth = 0
    obj_start = -1
    in_str = False
    esc = False
    for i in range(start + 1, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                obj_start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                spans.append((obj_start, i))
        elif ch == "]" and depth == 0:
            break
    return spans


def insert_audio(text: str, rels: list[str | None], nl: str) -> str:
    spans = _sentence_spans(text)
    if len(spans) != len(rels):
        raise ValueError(f"句子对象 {len(spans)} 个，audio 计划 {len(rels)} 条，不匹配")
    for (s, e), rel in reversed(list(zip(spans, rels))):
        if not rel:
            continue
        chunk = text[s:e]
        val = '"audio": ' + json.dumps(rel, ensure_ascii=False)
        if re.search(r'"audio"\s*:', chunk):
            chunk = re.sub(r'"audio"\s*:\s*"[^"]*"', val, chunk, count=1)
            text = text[:s] + chunk + text[e:]
            continue
        line_start = text.rfind(nl, 0, e) + len(nl)
        close_indent = text[line_start:e]
        if close_indent.strip():
            close_indent = ""
        prop_indent = close_indent + "  "
        snippet = "," + nl + prop_indent + val
        pos = line_start - len(nl)
        text = text[:pos] + snippet + text[pos:]
    return text


def save_article(article: dict) -> None:
    rels = [s.get("audio") or None for s in article["sentences"]]
    if not any(rels):
        return
    new_text = insert_audio(article["text"], rels, article["nl"])
    json.loads(new_text)
    tmp = article["path"].with_suffix(".json.tmp")
    tmp.write_bytes(new_text.encode("utf-8"))
    tmp.replace(article["path"])
    article["text"] = new_text


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--book", default="", help="相对 docs/library 的书目录，如 chinese-classics/journey-to-the-west")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--range", default="", help="ep001-ep010")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--voice", default=VOICE)
    ap.add_argument("--bitrate", default="24k")
    ap.add_argument("--style", default="A", choices=sorted(STYLES))
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--api-key", default=os.environ.get("MIMO_API_KEY", ""))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not shutil.which("ffmpeg"):
        log("找不到 ffmpeg，先安装再跑。")
        return 2

    paths: list[Path] = []
    base = (DOCS / "library" / args.book) if args.book else (DOCS / "library")
    if args.all or (args.book and not args.files):
        paths += sorted(p for p in base.rglob("*.json") if p.name != "index.json")
    paths += [Path(p) for p in args.files]
    paths = [p for p in paths if p.name != "index.json" and p.exists()]
    if args.range:
        m = re.match(r"^(\w+?)(\d+)-(\w+?)(\d+)$", args.range)
        if not m:
            log("--range 形如 ep001-ep010")
            return 2
        lo, hi = int(m.group(2)), int(m.group(4))
        paths = [p for p in paths if re.match(r"^[a-z]+0*(\d+)$", p.stem) and lo <= int(re.match(r"^[a-z]+0*(\d+)$", p.stem).group(1)) <= hi]
    if not paths:
        log("没有找到文章 JSON。")
        return 2

    articles = [a for a in (load_article(p) for p in paths) if a]
    total = sum(len(a["sentences"]) for a in articles)
    log(f"文章 {len(articles)} 篇，句子 {total} 句；voice={args.voice} style={args.style} bitrate={args.bitrate}")
    if args.dry_run:
        return 0
    if not args.api_key:
        log("缺少 API Key：设置环境变量 MIMO_API_KEY 或传 --api-key。")
        return 2

    stats = {"ok": 0, "skip": 0, "fail": 0}
    t0 = time.time()
    for a in articles:
        before = {"ok": 0, "skip": 0, "fail": 0}
        with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
            futs = [pool.submit(make_one, a, i, args.api_key, args.voice, args.bitrate,
                                args.force, STYLES[args.style]) for i in range(len(a["sentences"]))]
            for f in as_completed(futs):
                r = f.result()
                stats[r] += 1
                before[r] += 1
        save_article(a)
        log(f"{a['stem']}: ok {before['ok']} / skip {before['skip']} / fail {before['fail']}")
        for i, s in enumerate(a["sentences"]):
            if not s.get("audio"):
                log(f"  · 第 {i + 1} 句仍无音频：{s['en'][:60]}")

    size = sum(p.stat().st_size for p in base.rglob("audio/*/*.mp3"))
    log(f"\n完成：ok {stats['ok']}，skip {stats['skip']}，fail {stats['fail']}，"
        f"耗时 {time.time() - t0:.1f}s，音频总体积 {size / 1024 / 1024:.2f} MB")
    return 0 if stats["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
