"""How batches are read: the AI settings saved on the Settings page, and each batch's side and hints; the prompt they
make together, and a test read of one photo with settings not saved yet.
"""
import json, re, tempfile
from pathlib import Path

import db, nrdb, ocr, paths, validate
from paths import slug
from web.common import BUSY, IMAGE_EXT, NAME_OK, reading, running_batch, side_file


def packs_in_order():
    """(code, name) of every set and pack, by cycle, as the sets view lists them."""
    cycles = {c["code"]: c.get("position", 99) for c in nrdb.cycles()}
    return [(p["code"], p["name"]) for p in sorted(nrdb.packs(),
                                                  key=lambda p: (cycles.get(p["cycle_code"], 99), p["position"]))]


def check_hints(side, hints):
    """A batch's hints, checked and tidied: factions and sets as known codes in picker order, text on one line."""
    if side not in ("", "corp", "runner"):
        raise ValueError("side must be corp, runner or empty (mixed)")
    if not isinstance(hints, dict):
        raise ValueError("hints must be an object")
    out = {}
    for k, v in hints.items():
        if not re.fullmatch(r"[a-z_]{1,30}", str(k)):
            raise ValueError(f"hint {k!r}: a name of lowercase letters and _")
        if k == "narrow":  # match only the factions and sets picked (validate.py); not a prompt token
            if not isinstance(v, bool):
                raise ValueError("narrow: true or false")
        elif k in ("factions", "sets"):
            if not isinstance(v, list) or not all(isinstance(c, str) for c in v):
                raise ValueError(f"{k}: a list of codes")
            known = list(ocr.FACTIONS) if k == "factions" else [c for c, _ in packs_in_order()]
            bad = [c for c in v if c not in known]
            if bad:
                raise ValueError(f"{k}: unknown {', '.join(bad[:5])}")
            wrong = [ocr.FACTIONS[c][0] for c in v if k == "factions" and side and ocr.FACTIONS[c][1] != side]
            if wrong:
                raise ValueError(f"{', '.join(wrong)}: not a {side} faction")
            v = [c for c in known if c in set(v)]
        else:
            if not isinstance(v, str):
                raise ValueError(f"{k}: text, please")
            v = " ".join(v.split())
            if len(v) > 500:
                raise ValueError(f"{k}: 500 characters at most")
        if v:
            out[k] = v
    if len(out) > 20:
        raise ValueError("20 hints at most")
    return out


def pending_hints(name, row=None):
    """A batch's side and hints: as saved for its next reading (runs/<slug>/hints.json beside side.txt), else as its
    last import recorded them."""
    work = paths.work(name)
    if (work / "hints.json").exists():
        return side_file(slug(name)), json.loads((work / "hints.json").read_text())
    if row is None:
        with reading() as con:
            row = con.execute("SELECT side, hints FROM batches WHERE slug = ?", (slug(name),)).fetchone()
    return (row["side"], json.loads(row["hints"] or "{}")) if row else (side_file(slug(name)), {})


def save_hints(name, side, hints):
    """Keep a batch's side and hints for its next reading. Returns the hints as checked."""
    if not NAME_OK.match(name) or not (paths.PHOTOS / name).is_dir():
        raise ValueError(f"no photo folder named {name!r}")
    if name in BUSY:
        raise ValueError(f"{name} is being processed: wait for it to finish")
    hints = check_hints(side, hints)
    work = paths.work(name)
    work.mkdir(parents=True, exist_ok=True)
    if side:
        (work / "side.txt").write_text(side + "\n")
    elif (work / "side.txt").exists():
        (work / "side.txt").unlink()  # mixed batch: match against both sides
    (work / "hints.json").write_text(json.dumps(hints, indent=1) + "\n")
    return hints


AI_KEYS = {*ocr.DEFAULTS, "prompt"}  # the settings table also holds the NetrunnerDB ones (web/netrunnerdb.py)


def saved_settings(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings") if r["key"] in AI_KEYS}


def merged_settings(saved, body):
    """The saved settings with the dialog's changes on top: (strings as saved, checked settings, prompt template).
    The saved API key stays only while the address does: it's never sent anywhere it wasn't saved for. ValueError if
    they don't check out."""
    raw = dict(saved)
    for k, v in (body.get("settings") or {}).items():
        if k in ocr.DEFAULTS and k != "api_key":
            raw[k] = str(v).strip()
    address = lambda d: (d.get("base_url") or ocr.DEFAULTS["base_url"]).strip().rstrip("/")  # noqa: E731
    if str(body.get("api_key") or "").strip():
        raw["api_key"] = str(body["api_key"]).strip()
    elif body.get("clear_api_key") or address(raw) != address(saved):
        raw.pop("api_key", None)
    if "prompt" in body:
        prompt = str(body["prompt"]).replace("\r\n", "\n")
        if not prompt.strip():
            raise ValueError("The prompt is empty. Press Reset to default to start again from the original.")
        if len(prompt) > 20000:
            raise ValueError("The prompt is too long: 20,000 characters at most.")
        raw["prompt"] = prompt
    return raw, ocr.settings_from(raw), raw.get("prompt") or ocr.default_template()


def settings_view():
    with reading() as con:
        saved = saved_settings(con)
    defaults = {k: v for k, v in ocr.DEFAULTS.items() if k != "api_key"}
    return {"settings": {k: saved.get(k, d) for k, d in defaults.items()}, "defaults": defaults,
            "api_key_set": bool(saved.get("api_key")), "prompt": saved.get("prompt") or ocr.default_template(),
            "default_prompt": ocr.default_template(), "reply_format": ocr.reply_format(), "tokens": ocr.TOKENS,
            "styles": list(ocr.STYLES), "running": running_batch(),
            "factions": [{"code": c, "name": n, "side": s} for c, (n, s) in ocr.FACTIONS.items()]}


def write_settings(con, body):
    """Save the settings dialog. Only what differs from the defaults is kept; the API key is never logged.
    Returns {changed, key_removed}: key_removed when the address changed and took the saved key with it."""
    saved = saved_settings(con)
    raw, _, _ = merged_settings(saved, body)
    keep = {k: v for k, v in raw.items()
            if v != "" and v != (ocr.default_template() if k == "prompt" else ocr.DEFAULTS.get(k))}
    out = {"changed": keep != saved, "key_removed": "api_key" in saved and "api_key" not in keep
           and not body.get("clear_api_key")}
    if keep == saved:
        return out
    con.executemany("DELETE FROM settings WHERE key = ?", [(k,) for k in AI_KEYS])
    con.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", sorted(keep.items()))
    hide = lambda d: {k: "(set)" if k == "api_key" else v for k, v in d.items()}  # noqa: E731
    db.log(con, "settings", before=hide(saved), after=hide(keep))
    return out


def hint_form():
    """What a batch's hint fields need: the factions, the tokens the prompt uses (a text field for each of your own
    {words}), and whether narrowing is on by default."""
    with reading() as con:
        raw, s, template = merged_settings(saved_settings(con), {})
    used = ocr.tokens(template)
    return {"factions": [{"code": c, "name": n, "side": sd} for c, (n, sd) in ocr.FACTIONS.items()],
            "uses": used, "own": [k for k in used if k not in ocr.TOKENS], "narrow": s["narrow"]}


def preview_prompt(body):
    """The prompt as a batch's reading would send it: the page's prompt (saved or not) with that batch's side and hints
    filled in, then the reply format. No batch: no hints."""
    name = str(body.get("batch") or "")
    with reading() as con:
        _, _, template = merged_settings(saved_settings(con), body)
    side, hints = pending_hints(name) if name and NAME_OK.match(name) else ("", {})
    return {"prompt": ocr.render(template, ocr.hint_values(side, hints, dict(packs_in_order()))),
            "side": side, "hints": hints, "tokens": ocr.tokens(template)}


def limit_text(side, hints):
    """What a batch's upload form limited recognition to, in words."""
    factions = [ocr.FACTIONS[c][0] for c in hints.get("factions") or [] if c in ocr.FACTIONS] if hints.get("narrow") else []
    sets = [n for c, n in packs_in_order() if c in set(hints.get("sets") or [])] if hints.get("narrow") else []
    what = " ".join(x for x in ({"corp": "Corp", "runner": "Runner"}.get(side, ""), "cards") if x)
    if factions:
        what += " from " + ", ".join(dict.fromkeys(factions))
    if sets:
        what += (" in " if not factions else ", in ") + (", ".join(sets) if len(sets) <= 4 else f"{len(sets)} sets")
    return f"Only {what} were looked for, as set on this batch's upload form."


def test_read(body):
    """Read one photo of a batch with the dialog's settings, saved or not, and the batch's hints: what the model
    replied and which titles that matches."""
    name = str(body.get("batch") or "")
    if not NAME_OK.match(name) or not (paths.PHOTOS / name).is_dir():
        raise ValueError("pick a batch that has photos")
    with reading() as con:
        _, s, template = merged_settings(saved_settings(con), body)
    work = paths.work(name)
    side, hints = pending_hints(name)
    prompt = ocr.render(template, ocr.hint_values(side, hints, dict(packs_in_order())))
    effort = s["efforts"][0]
    paths.RUNS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.RUNS) as tmp:
        jpegs = sorted((work / "jpeg").glob("*.jpg")) if (work / "jpeg").is_dir() else []
        if jpegs:
            photo = jpegs[0]
        else:  # not converted yet: convert the first photo just for this
            import imgtool
            src = next((f for f in sorted((paths.PHOTOS / name).iterdir()) if f.suffix.lower() in IMAGE_EXT), None)
            if src is None:
                raise ValueError(f"{name!r} has no photos")
            photo = Path(tmp) / (src.stem + ".jpg")
            imgtool.convert(str(src), str(photo))
        try:
            r = ocr.read_photo(s, prompt, photo, effort)
        except RuntimeError as e:
            raise ValueError(f"the request failed: {e}") from None
        m = validate.Matcher(work)
        limited = m.limited and limit_text(side, hints)  # this batch's side, factions and sets
        matched, unmatched = [], []
        for sl in (r["json"] or {}).get("slots") or []:
            key, label = m.read_slot(sl)
            if key:
                matched.append(m.title(key))
            elif label != "skip":
                unmatched.append(f'{sl.get("pos")}: {label}')
    return {"batch": name, "photo": photo.stem, "effort": effort, "seconds": round(r["seconds"], 1),
            "tokens": (r["usage"] or {}).get("completion_tokens"), "parsed": r["json"] is not None,
            "matched": matched, "unmatched": unmatched, "limited": limited, "prompt": prompt, "reply": r["reply"][-20000:]}
