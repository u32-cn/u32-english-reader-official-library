#!/usr/bin/env python3
"""NCE 逐句 words 补全 + explanation 重做（对齐西游记质量标准）。

用法:
  python3 tools/enrich_nce.py --pilot                 # 试点 3 篇
  python3 tools/enrich_nce.py --all                   # 全量 nce1~nce4
  python3 tools/enrich_nce.py --file nce2/lesson_10.json

后台运行: nohup python3 tools/enrich_nce.py --all >> .vtxf-ai-work/temp/enrich_nce/run.log 2>&1 &
断点续传: 状态文件 state.json 记录已完成篇目，重跑自动跳过。
"""
import argparse
import concurrent.futures
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "docs", "library", "english-learning")
WORK = os.path.join(ROOT, ".vtxf-ai-work", "temp", "enrich_nce")
STATE = os.path.join(WORK, "state.json")

API_URL = "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions"
MODEL = "glm-5.3-flash"
BOOKS = ["nce1", "nce2", "nce3", "nce4"]
BATCH = 6          # 每次请求的句子数
MAX_LESSON_RETRY = 3
MAX_API_RETRY = 5

FEWSHOT = """下面是「西游记」资料库中符合质量标杆的 2 个样例，请严格模仿其风格：

样例1 句子: en="Suddenly powerful light shot from his eyes." zh="突然，猴子的双眼射出了强光。"
words: {"suddenly": {"zh": "突然、猛地（事情出乎意料地发生）", "pos": "adv.", "ipa": "/ˈsʌdənli/"}, "powerful": {"zh": "强劲的、有力的（指光芒很强烈）", "pos": "adj.", "ipa": "/ˈpaʊərfl/"}, "light": {"zh": "光、光芒（此指眼中射出的亮光）", "pos": "n.", "ipa": "/laɪt/"}, "shot": {"zh": "射出、迸发（shoot 的过去式，指光飞射而出）", "pos": "v.", "ipa": "/ʃɑːt/"}, "from": {"zh": "从、自（表示光的来源出处）", "pos": "prep.", "ipa": "/frʌm/"}, "his": {"zh": "他的（第三人称单数男性所有格）", "pos": "pron.", "ipa": "/hɪz/"}, "eyes": {"zh": "眼睛（eye 的复数，指两只眼睛）", "pos": "n.", "ipa": "/aɪz/"}}
explanation: "**重点单词**：suddenly：突然；powerful：强大的；light：光；shot：射出；eyes：眼睛。\\n**短语**：shot from = 从……射出来；powerful light = 强光。\\n**语法**：shot 是 shoot 的过去式，像箭一样射出去。Suddenly 表示事情发生得很突然。\\n**整句意思**：突然，猴子的双眼射出了强光。"

样例2 句子: en="It was made in Germany in 1681." zh="是1681年德国造的。"
words: {"made": {"zh": "制作、制造（make 的过去分词，此指乐器被造出来）", "pos": "v.", "ipa": "/meɪd/"}, "Germany": {"zh": "德国（欧洲国家，专有名词）", "pos": "n.", "ipa": "/ˈdʒɜːməni/"}, "in": {"zh": "在（表示地点/时间范围）", "pos": "prep.", "ipa": "/ɪn/"}}
explanation: "**语法**：一般过去时被动语态 was made in Germany「由德国制造」，动作执行者不重要故用被动。\\n**短语**：be made in + 地点「由某地制造」；in 1681 表年份。\\n**整句意思**：它是1681年在德国制造的。"
"""

SYSTEM = (
    "你是英语学习资料编辑，为中英对照分级读物逐句编写词释义与语法解析。"
    "只输出 JSON，不要输出任何其他文字。"
)

INSTR = FEWSHOT + """
现在处理一篇《新概念英语》课文。我会给你全部句子（en=英文原句, zh=现有译文）。请逐句输出：

1. words：收录该句 5~9 个值得学习的词/词组（实词优先，含关键虚词、固定搭配；人名地名等专有名词可收）。每个词条：
   - "zh": 本句语境下的中文释义，后跟中文括注补充用法/语境说明，如 "突然、猛地（事情出乎意料地发生）"
   - "pos": 词性（n./v./adj./adv./pron./prep./conj./art./num./interj./phr.）
   - "ipa": 英式音标，格式 /.../
   键为小写原词或词组（保留原文形态如过去式/复数）。禁止空对象。
2. explanation：多行字符串，用 "\\n" 分行，每行以 "**节名**：" 开头，按需选用以下分节（简单句可少于全部分节，但至少 2 节）：
   - **重点单词**：本句关键 2~4 词简释
   - **短语**：固定搭配与词组
   - **语法**：时态、句型、从句、被动等结构分析
   - **课文背景**：涉及课文情节或文化背景时补充
   - **整句意思**：用更口语化的中文复述全句（不要照抄 zh）

要求：
- 严禁改动 en 和 zh，严禁增删句子，输出数组长度必须等于输入句子数。
- 解释要准确、具体、贴合本句语境，禁止空泛套话。
- 只输出 JSON：{"sentences": [{"words": {...}, "explanation": "..."}, ...]}，数组顺序与输入一致。
"""


def load_key():
    auth = os.path.expanduser("~/.local/share/opencode/auth.json")
    with open(auth) as f:
        return json.load(f)["zhipuai-coding-plan"]["key"]


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def call_api(messages):
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": 32000,
    }).encode()
    req = urllib.request.Request(
        API_URL, data=body,
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
        method="POST")
    for attempt in range(1, MAX_API_RETRY + 1):
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = json.load(resp)
            choice = data["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ValueError("output truncated (finish_reason=length)")
            content = choice["message"]["content"]
            usage = data.get("usage", {})
            return content, usage
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:500]
            log(f"  API HTTP {e.code} body={body}")
            wait = 20 * attempt if e.code in (429, 500, 502, 503) else 5
            log(f"  API HTTP {e.code}, retry {attempt}/{MAX_API_RETRY} in {wait}s")
            time.sleep(wait)
        except Exception as e:
            log(f"  API error: {e}, retry {attempt}/{MAX_API_RETRY}")
            time.sleep(10 * attempt)
    raise RuntimeError("API retries exhausted")


def parse_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object found")
    return json.loads(m.group(0))


IPA_RE = re.compile(r"^/.*?/$")


def validate_chunk(items, sents):
    if len(items) != len(sents):
        raise ValueError(f"len mismatch: got {len(items)} want {len(sents)}")
    for i, (it, s) in enumerate(zip(items, sents)):
        w = it.get("words")
        e = it.get("explanation")
        if not isinstance(w, dict) or len(w) < (1 if len(s["en"]) <= 25 else 3):
            raise ValueError(f"sentence {i}: words missing/short")
        for k, v in w.items():
            if not v.get("zh") or not v.get("pos") or not IPA_RE.match(v.get("ipa", "")):
                raise ValueError(f"sentence {i}: word '{k}' fields bad: {v}")
        if not isinstance(e, str) or e.count("**") < 4 or len(e) < 40:
            raise ValueError(f"sentence {i}: explanation too thin: {e!r:.80}")


def process_lesson(path, rel):
    with open(path) as f:
        data = json.load(f)
    sents = [{"en": s["en"], "zh": s["zh"]} for s in data["sentences"]]
    total_batches = (len(sents) + BATCH - 1) // BATCH
    for bi in range(total_batches):
        chunk = sents[bi * BATCH:(bi + 1) * BATCH]
        user = INSTR + "\n课文句子：\n" + json.dumps(chunk, ensure_ascii=False)
        for lesson_attempt in range(1, MAX_LESSON_RETRY + 1):
            try:
                content, usage = call_api([
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": user},
                ])
                obj = parse_json(content)
                items = obj["sentences"] if isinstance(obj, dict) else obj
                validate_chunk(items, chunk)
                for j, it in enumerate(items):
                    data["sentences"][bi * BATCH + j]["words"] = it["words"]
                    data["sentences"][bi * BATCH + j]["explanation"] = it["explanation"]
                log(f"  batch {bi + 1}/{total_batches} ok "
                    f"(tokens in={usage.get('prompt_tokens')} out={usage.get('completion_tokens')})")
                break
            except Exception as ex:
                log(f"  batch {bi + 1} attempt {lesson_attempt} failed: {ex}")
                time.sleep(15 * lesson_attempt)
        else:
            log(f"  batch {bi + 1} falling back to per-sentence calls")
            for j, one in enumerate(chunk):
                one_user = INSTR + "\n课文句子：\n" + json.dumps([one], ensure_ascii=False)
                for single_attempt in range(1, MAX_LESSON_RETRY + 1):
                    try:
                        content, usage = call_api([
                            {"role": "system", "content": SYSTEM},
                            {"role": "user", "content": one_user},
                        ])
                        obj = parse_json(content)
                        items = obj["sentences"] if isinstance(obj, dict) else obj
                        validate_chunk(items, [one])
                        data["sentences"][bi * BATCH + j]["words"] = items[0]["words"]
                        data["sentences"][bi * BATCH + j]["explanation"] = items[0]["explanation"]
                        break
                    except Exception as ex:
                        log(f"  sentence {bi * BATCH + j} attempt {single_attempt} failed: {ex}")
                        time.sleep(10 * single_attempt)
                else:
                    raise RuntimeError(f"{rel} sentence {bi * BATCH + j} failed after fallbacks")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)
    return len(sents)


def load_state():
    if os.path.exists(STATE):
        with open(STATE) as f:
            return json.load(f)
    return {}


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def collect(files):
    out = []
    for rel in files:
        out.append((os.path.join(LIB, rel), rel))
    return out


def main():
    global KEY
    KEY = load_key()
    os.makedirs(WORK, exist_ok=True)
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pilot", action="store_true")
    g.add_argument("--all", action="store_true")
    g.add_argument("--file", action="append", help="相对 english-learning 的路径，可多次")
    g.add_argument("--book", action="append", help="整册，如 nce3，可多次")
    ap.add_argument("--workers", type=int, default=1)
    args = ap.parse_args()

    if args.pilot:
        files = ["nce2/lesson_10.json", "nce3/lesson_10.json", "nce4/lesson_1.json"]
    elif args.file:
        files = args.file
    elif args.book:
        files = []
        for b in args.book:
            files += sorted(f"{b}/{x}" for x in os.listdir(os.path.join(LIB, b))
                            if x.startswith("lesson_") and x.endswith(".json"))
    else:
        files = []
        for b in BOOKS:
            files += sorted(f"{b}/{x}" for x in os.listdir(os.path.join(LIB, b))
                            if x.startswith("lesson_") and x.endswith(".json"))

    jobs = collect(files)
    state = load_state()
    todo = [(p, r) for p, r in jobs if state.get(r) != "done"]
    log(f"total {len(jobs)} lessons, todo {len(todo)}")
    lock = threading.Lock()
    counters = {"done": 0, "failed": 0}

    def run_one(idx_path_rel):
        i, path, rel = idx_path_rel
        t0 = time.time()
        log(f"[{i}/{len(todo)}] {rel} start")
        try:
            n = process_lesson(path, rel)
            with lock:
                state[rel] = "done"
                counters["done"] += 1
            log(f"[{i}/{len(todo)}] {rel} done: {n} sentences in {time.time() - t0:.0f}s")
        except Exception as ex:
            with lock:
                state[rel] = "failed"
                counters["failed"] += 1
            log(f"[{i}/{len(todo)}] {rel} FAILED: {ex}")
        with lock:
            save_state(state)

    workers = min(args.workers, len(todo)) or 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(run_one, [(i, p, r) for i, (p, r) in enumerate(todo, 1)]))
    failed = [r for r, v in state.items() if v != "done"]
    log(f"ALL FINISHED. ok={counters['done']} failed={counters['failed']} {failed[:10]}")


if __name__ == "__main__":
    main()
