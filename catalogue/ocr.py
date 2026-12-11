#!/usr/bin/env python3
"""Read binder-page photos with a vision model behind an OpenAI-compatible chat-completions endpoint.

Usage: ocr.py <jpeg-dir> <out-dir> [--effort E] [--parallel N] [--only <photo>[,<photo>...]]

Writes <out-dir>/<photo>.json per photo (the JSON object in the reply), <photo>.bad when the reply holds none, and
<photo>.err when the request failed. Photos already read are skipped, unless the request has changed since they were
read (out-dir/request.txt): then the folder's reads are cleared and every photo is read again. Exits with status 2
when there were photos to read and every request failed (the endpoint is down or refuses).

One streamed request per photo: the prompt, then the photo, turned upright by its EXIF tag (JPEGs converted
on macOS carry one), fitted to the image side and sent as WebP. That's what the first reading tool sent, less its
own system prompt. The reply's reasoning is ignored. Needs Pillow.

Settings come from the environment: serve.py passes the ones saved on the page. The defaults are placeholders: set the real ones there.
  OCR_BASE_URL        endpoint, up to /v1               OCR_API_KEY      sent as a Bearer token when set
  OCR_MODEL           model id                          OCR_THINKING_STYLE  chat_template_kwargs | reasoning_effort | none
  OCR_EFFORTS         the three reads' efforts          OCR_MAX_TOKENS   reply limit; 0 sends none
  OCR_IMAGE_SIDE      photo's long side, px             OCR_PARALLEL     requests at once
  OCR_TIMEOUT         seconds per request               OCR_EXTRA        JSON object merged into every request
  OCR_PROMPT_FILE     the prompt as sent; default: ocr-prompt.md with no hints, then ocr-reply-format.md
  OCR_CROPS           on | off: run-binder.sh's close-up pass (each card read again on its own)
  OCR_NARROW          on | off: whether a new batch's hints also narrow matching (the batch forms' default)
serve.py also uses settings_from(), to_env(), render(), tokens(), hint_values(), read_photo(), FACTIONS and TOKENS.
"""
import argparse, base64, importlib.util, io, json, os, re, socket, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULTS = {
    "base_url": "http://localhost:8080/v1",
    "api_key": "",
    "model": "",
    "thinking_style": "chat_template_kwargs",
    "efforts": "low,medium,xhigh",
    "max_tokens": "32768",
    "image_side": "1568",
    "parallel": "2",
    "timeout": "600",
    "extra": "{}",
    "crops": "on",
    "narrow": "off",
}
STYLES = ("chat_template_kwargs", "reasoning_effort", "none")
WEBP_QUALITY = 80
USER_AGENT = "Netdecker/" + (os.environ.get("NETDECKER_VERSION") or "dev")  # as nrdb.USER_AGENT: ocr.py runs on its own
RETRY_WAIT = float(os.environ.get("OCR_RETRY_WAIT", 30))  # a proxy that wakes the AI machine may still be waking it
RECORD = "request.txt"  # not .json: validate.py and the batch status read every .json in a read folder as a photo

TOKEN = re.compile(r"\{([a-z_]+)\}")
FACTIONS = {  # code: (name, side), in the order the pickers show them
    "haas-bioroid": ("Haas-Bioroid", "corp"), "jinteki": ("Jinteki", "corp"), "nbn": ("NBN", "corp"),
    "weyland-consortium": ("Weyland Consortium", "corp"), "neutral-corp": ("Neutral", "corp"),
    "anarch": ("Anarch", "runner"), "criminal": ("Criminal", "runner"), "shaper": ("Shaper", "runner"),
    "adam": ("Adam", "runner"), "apex": ("Apex", "runner"), "sunny-lebeau": ("Sunny Lebeau", "runner"),
    "neutral-runner": ("Neutral", "runner")}
TOKENS = {  # the tokens a batch's form has pickers for; any other {word} in the prompt gets a text field
    "side": "Corp or Runner, as picked on the upload form. Empty when Mixed",
    "factions": "The factions picked on the upload form, such as Criminal, Neutral",
    "sets": "The sets picked on the upload form, such as Core Set, What Lies Ahead",
    "note": "The note typed on the upload form",
}


LABELS = {"max_tokens": "Reply limit", "image_side": "Photo size", "parallel": "At the same time", "timeout": "Timeout",
          "crops": "Card check", "narrow": "Factions and sets"}  # as the settings page names them, for error messages


def settings_from(values):
    """Checked, typed settings from strings keyed as DEFAULTS is (missing or blank: the default). ValueError if bad."""
    v = {k: str(values.get(k) if values.get(k) not in (None, "") else d).strip() for k, d in DEFAULTS.items()}

    def number(k, lo, hi):
        try:
            n = int(v[k])
        except ValueError:
            raise ValueError(f"{LABELS[k]}: enter a whole number") from None
        if not lo <= n <= hi:
            raise ValueError(f"{LABELS[k]}: enter a number from {lo:,} to {hi:,}")
        return n

    if not re.match(r"^https?://[^\s/]+", v["base_url"]):
        raise ValueError("Address: enter a web address starting with http:// or https://")
    if v["thinking_style"] not in STYLES:
        raise ValueError(f"Thinking: pick one of the options ({', '.join(STYLES)})")
    efforts = [e.strip() for e in v["efforts"].split(",")]
    if len(efforts) != 3 or not all(re.match(r"^[A-Za-z0-9_-]{1,20}$", e) for e in efforts):
        raise ValueError("Effort levels: tick exactly three, named with letters, numbers, - and _ only")
    try:
        extra = json.loads(v["extra"])
    except ValueError:
        raise ValueError("Extra JSON: this isn't valid JSON") from None
    if not isinstance(extra, dict):
        raise ValueError("Extra JSON: write it in braces, such as {\"temperature\": 0.7}")
    for k in ("crops", "narrow"):
        if v[k] not in ("on", "off"):
            raise ValueError(f"{LABELS[k]}: must be on or off")
    return {"base_url": v["base_url"].rstrip("/"), "api_key": v["api_key"], "model": v["model"],
            "thinking_style": v["thinking_style"], "efforts": efforts, "max_tokens": number("max_tokens", 0, 1_000_000),
            "image_side": number("image_side", 256, 4096), "parallel": number("parallel", 1, 16),
            "timeout": number("timeout", 10, 7200), "extra": extra, "crops": v["crops"] == "on",
            "narrow": v["narrow"] == "on"}


def env_settings():
    return settings_from({k: os.environ.get("OCR_" + k.upper()) for k in DEFAULTS})


def to_env(s):
    """Checked settings as the OCR_* environment a run gets."""
    return {"OCR_" + k.upper(): ",".join(v) if k == "efforts" else json.dumps(v) if k == "extra"
            else ("on" if v else "off") if isinstance(v, bool) else str(v) for k, v in s.items()}


# --- the prompt ---------------------------------------------------------------------------------------------------

def default_template():
    return (HERE / "ocr-prompt.md").read_text()


def reply_format():
    return (HERE / "ocr-reply-format.md").read_text()


def tokens(template):
    """The tokens a prompt uses, in order of first use."""
    return list(dict.fromkeys(TOKEN.findall(template)))


def render(template, values):
    """The prompt as sent: the template with its tokens filled in, then the fixed reply format. A line holding a token
    with no value is left out, and blank lines left behind are merged, so a batch without hints gets the plain prompt."""
    lines = []
    for line in template.splitlines():
        if any(not " ".join(str(values.get(n) or "").split()) for n in TOKEN.findall(line)):
            continue
        lines.append(TOKEN.sub(lambda m: " ".join(str(values[m.group(1)]).split()), line))
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    return text + "\n\n" + reply_format().strip("\n")


def hint_values(side, hints, pack_names):
    """Token values for a batch. side: corp, runner or ''. hints: {"factions": [codes], "sets": [pack codes],
    "note": text, and any other token: text}."""
    values = {k: v for k, v in hints.items() if isinstance(v, str)}
    values["side"] = {"corp": "Corp", "runner": "Runner"}.get(side, "")
    values["factions"] = ", ".join(dict.fromkeys(FACTIONS.get(c, (c,))[0] for c in hints.get("factions") or []))
    values["sets"] = ", ".join(pack_names.get(c, c) for c in hints.get("sets") or [])
    return values


# --- one request ----------------------------------------------------------------------------------------------------

def photo_url(path, side):
    """The photo as sent: upright by its EXIF tag, at most side px on its long side, WebP, as a data URL."""
    from PIL import Image, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=WEBP_QUALITY)
    return "data:image/webp;base64," + base64.b64encode(buf.getvalue()).decode()


def request_body(s, prompt, url, effort):
    body = {"model": s["model"],
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                      {"type": "image_url", "image_url": {"url": url}}]}],
            "stream": True, "stream_options": {"include_usage": True}}
    if s["max_tokens"]:  # OpenAI's reasoning models refuse max_tokens
        body["max_completion_tokens" if s["thinking_style"] == "reasoning_effort" else "max_tokens"] = s["max_tokens"]
    if s["thinking_style"] == "chat_template_kwargs":  # llama.cpp with a Qwen template, as the first tool sent it
        body["chat_template_kwargs"] = {"preserve_thinking": True, "enable_thinking": True, "reasoning_effort": effort}
    elif s["thinking_style"] == "reasoning_effort":
        body["reasoning_effort"] = effort
    for k, v in s["extra"].items():  # one level deep, so extra can add to chat_template_kwargs
        body[k] = {**body[k], **v} if isinstance(v, dict) and isinstance(body.get(k), dict) else v
    return body


class Transient(Exception):
    """Worth one more try: no connection, a timeout, 429 or a 5xx."""


def ask(s, body):
    """Send one request; return (reply content, usage or None). Raises Transient or RuntimeError."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream", "User-Agent": USER_AGENT}
    if s["api_key"]:
        headers["Authorization"] = "Bearer " + s["api_key"]
    req = urllib.request.Request(s["base_url"] + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
    deadline = time.time() + s["timeout"]
    content, usage = [], None
    try:
        with urllib.request.urlopen(req, timeout=s["timeout"]) as r:
            if "text/event-stream" not in r.headers.get("Content-Type", ""):  # a server that doesn't stream
                d = json.loads(r.read())
                return (d["choices"][0]["message"].get("content") or ""), d.get("usage")
            for raw in r:
                if time.time() > deadline:
                    raise Transient(f"no complete reply in {s['timeout']} s")
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                d = json.loads(data)
                if d.get("error"):
                    raise RuntimeError(f"endpoint error: {json.dumps(d['error'])[:300]}")
                usage = d.get("usage") or usage
                for choice in d.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content")
                    if isinstance(piece, str):
                        content.append(piece)
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        if e.code == 429 or e.code >= 500:
            raise Transient(f"HTTP {e.code}: {detail}") from None
        raise RuntimeError(f"HTTP {e.code}: {detail}") from None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
        raise Transient(f"{type(e).__name__}: {getattr(e, 'reason', e)}") from None
    return "".join(content), usage


def models(s):
    """The models the endpoint lists (GET /models), for the settings page: [{"id", "vision"}], vision True, False or
    None when the server doesn't say. ValueError if it can't list them."""
    headers = {"User-Agent": USER_AGENT, **({"Authorization": "Bearer " + s["api_key"]} if s["api_key"] else {})}

    def get(url, timeout=30):
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            return json.loads(r.read())
    try:
        d = get(s["base_url"] + "/models")
    except urllib.error.HTTPError as e:
        raise ValueError(f"The server at {s['base_url']} wouldn't list its models (HTTP error {e.code})") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ValueError(f"Couldn't reach the server at {s['base_url']}: {getattr(e, 'reason', e)}") from None
    found = {}
    for m in (d.get("data") if isinstance(d, dict) else None) or []:
        if isinstance(m, dict) and isinstance(m.get("id"), str):
            found[m["id"]] = sees_images(m)
    for m in (d.get("models") if isinstance(d, dict) else None) or []:  # llama.cpp: capabilities beside "data"
        if isinstance(m, dict):
            for k in ("model", "name", "id"):
                if isinstance(m.get(k), str) and m[k] in found and found[m[k]] is None:
                    found[m[k]] = sees_images(m)
    if found and all(v is None for v in found.values()) and s["base_url"].endswith("/v1"):
        try:  # LM Studio says so only in its own API: "type": "vlm"
            for m in get(s["base_url"][:-3] + "/api/v0/models", timeout=5).get("data") or []:
                if isinstance(m, dict) and m.get("id") in found:
                    found[m["id"]] = sees_images(m)
        except (urllib.error.URLError, OSError, ValueError, AttributeError):
            pass
    return [{"id": k, "vision": v} for k, v in sorted(found.items())]


def sees_images(m):
    """Whether a model entry says it takes images: True, False, or None when it doesn't say. Servers say it in their
    own ways: OpenRouter's architecture.input_modalities, llama.cpp's capabilities list ("multimodal"), LM Studio's type
    ("vlm"), or a "vision" flag anywhere (llama-swap passes on whatever metadata its config gives a model)."""
    said = None

    def walk(x, depth=0):
        nonlocal said
        if depth > 4 or said is True:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                key = str(k).lower()
                if key in ("vision", "multimodal", "image_input", "supports_vision") and isinstance(v, bool):
                    said = v if said is None or v else said
                elif key in ("input_modalities", "modalities", "input") and isinstance(v, (list, str)):
                    vals = [str(e).lower() for e in (v if isinstance(v, list) else [v])]
                    said = any(e in ("image", "images", "vision") for e in vals) or (said or False)
                elif key == "type" and v in ("vlm", "llm"):
                    said = v == "vlm" or (said or False)
                elif key == "capabilities" and isinstance(v, list):
                    vals = [str(e).lower() for e in v]
                    said = any(e in ("vision", "multimodal", "image") for e in vals) or (said or False)
                else:
                    walk(v, depth + 1)
        elif isinstance(x, list):
            for e in x:
                walk(e, depth + 1)
    walk(m)
    return said


def reply_json(text):
    """The JSON object in a reply (as run-ocr.sh took it: first { to last }), or None."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # servers that put the reasoning in the content
    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def read_photo(s, prompt, path, effort):
    """Read one photo, with one more try on a transient failure. Returns {"reply", "json", "usage", "seconds"};
    raises RuntimeError when the request failed."""
    body = request_body(s, prompt, photo_url(path, s["image_side"]), effort)
    t0 = time.time()
    for attempt in (1, 2):
        try:
            text, usage = ask(s, body)
            break
        except Transient as e:
            if attempt == 2:
                raise RuntimeError(str(e)) from None
            time.sleep(RETRY_WAIT)
    return {"reply": text, "json": reply_json(text), "usage": usage, "seconds": time.time() - t0}


# --- a folder of photos ---------------------------------------------------------------------------------------------

def record(s, prompt, effort):
    """What a folder's reads depend on (the API key, parallel and timeout don't change a read)."""
    return {"base_url": s["base_url"], "model": s["model"], "thinking_style": s["thinking_style"], "effort": effort,
            "max_tokens": s["max_tokens"], "image_side": s["image_side"], "extra": s["extra"], "prompt": prompt}


def prepare(out, s, prompt, effort, mine=None):
    """Clear the folder's reads if they were made with a different request; then record this one. Reads made before
    request.txt existed were the first reading tool's, with the default settings and no hints. mine (a test on a file name): reading
    only some photos (--only): just their reads are cleared, and the record changes only if no other photo has one."""
    want = record(s, prompt, effort)
    f = out / RECORD
    if f.exists():
        had = json.loads(f.read_text())
    else:
        had = record(settings_from({}), render(default_template(), {}), effort)
    reads = [p for p in out.iterdir() if p.suffix in (".json", ".bad", ".err")]
    if mine and any(not mine(p) for p in reads):
        if had != want:
            for p in reads:
                if mine(p):
                    p.unlink()
        return
    if had != want and reads:
        for p in reads:
            p.unlink()
        print(f"the request has changed since {out.name}'s photos were processed: processing all {len(reads)} again", flush=True)
    f.write_text(json.dumps(want, indent=1) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jpegs", type=Path, help="the folder of photos to read")
    ap.add_argument("out", type=Path, help="the folder the reads go in")
    ap.add_argument("--effort", help="this read's effort (default: the first of OCR_EFFORTS)")
    ap.add_argument("--parallel", type=int, help="requests at once (default: OCR_PARALLEL)")
    ap.add_argument("--only", metavar="PHOTOS", help="only these photos (comma-separated), and their close-ups")
    a = ap.parse_args()
    jpegs, out = a.jpegs, a.out
    try:
        s = env_settings()
    except ValueError as e:
        sys.exit(f"ocr.py: {e}")
    if importlib.util.find_spec("PIL") is None:  # fail now, not once per photo
        sys.exit("ocr.py: No module named 'PIL'")
    effort = a.effort or s["efforts"][0]
    parallel = a.parallel or int(s["parallel"])
    pf = os.environ.get("OCR_PROMPT_FILE")
    prompt = Path(pf).read_text() if pf else render(default_template(), {})
    out.mkdir(parents=True, exist_ok=True)
    only = set(a.only.split(",")) if a.only else None
    mine = (lambda p: p.stem in only or p.stem.rsplit(".", 1)[0] in only) if only else None  # <photo>.<pos>: close-ups
    prepare(out, s, prompt, effort, mine)

    photos = sorted(jpegs.glob("*.jpg"))
    if mine:
        photos = [p for p in photos if mine(p)]
    todo = [p for p in photos if not ((out / f"{p.stem}.json").exists() and (out / f"{p.stem}.json").stat().st_size)]
    lock, counts = threading.Lock(), {"ok": 0, "bad": 0, "err": 0}

    def one(path):
        base = path.stem
        try:
            r = read_photo(s, prompt, path, effort)
        except Exception as e:  # noqa: BLE001  (one photo's failure mustn't stop the rest)
            (out / f"{base}.err").write_text(f"{e}\n")
            with lock:
                counts["err"] += 1
                print(f"ERR  {base}  {e}"[:300], flush=True)
            return
        used = (r["usage"] or {}).get("completion_tokens")
        took = f"  {r['seconds']:.0f}s" + (f"  {used} tokens" if used else "")
        if r["json"] is not None:
            (out / f"{base}.json").write_text(json.dumps(r["json"]) + "\n")
            for stale in (out / f"{base}.err", out / f"{base}.bad"):
                stale.unlink(missing_ok=True)
            kind = "ok"
        else:
            (out / f"{base}.bad").write_text(r["reply"] + "\n")
            kind = "bad"
        with lock:
            counts[kind] += 1
            print(f"{'ok  ' if kind == 'ok' else 'BAD '} {base}{took}", flush=True)

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        list(pool.map(one, todo))
    print(f"{out.name}: {counts['ok']} processed, {counts['bad']} unusable replies, {counts['err']} failed requests, "
          f"{len(photos) - len(todo)} already processed", flush=True)
    if todo and counts["err"] == len(todo):
        sys.exit(2)


if __name__ == "__main__":
    main()
