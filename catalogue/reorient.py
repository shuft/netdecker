#!/usr/bin/env python3
"""Fix sideways photos: phones can't tell which way is up when shooting straight down.

Usage:
  reorient.py <work-dir>                  test poor pages at 90/270 and rotate the winners
  reorient.py --settle <work-dir>         after re-reading: keep rotations that improved the
                                          3-read vote, revert the rest (old reads are restored)
To turn a photo by hand, use the Review screen (it records the turn as "manual", below).

rotations.txt lines: "<photo> <deg> <pending|kept|reverted|unchanged> <accepted before> [<accepted after>]".
"<photo> <deg> manual": turned by hand on the Review screen (serve.py), <deg> from the photo as shot; left alone here.

For each photo where few of the cards seen were accepted, read it once rotated
90° clockwise and once counter-clockwise (at the second read's effort). If a rotation matches
clearly more real card titles than the as-shot read, rotate the working JPEG,
record it in <work-dir>/rotations.txt, and move the photo's old reads to
<work-dir>/prerot/ so the next run-binder.sh pass reads it again. A single read
can be fooled, so --settle judges each rotation by the full vote afterwards.
"""
import csv, os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python3 -I
from paths import OLD_READS, READS as RUNS  # noqa: E402
from validate import Matcher, load_json  # noqa: E402

POOR = 0.6     # accepted / cards seen below this -> try rotating
MARGIN = 2     # a rotation must match at least this many more titles


def matched(m, d):
    return sum(1 for s in d.get("slots", []) if m.read_slot(s)[0])


def photo_rows(work):
    with open(work / f"{work.name}-photos.csv", newline="") as fh:
        return list(csv.DictReader(fh))


def accepted_now(work):
    return {r["photo"]: int(r["accepted"]) for r in photo_rows(work)}


def rotate(work, p, deg, log):
    """Rotate the working JPEG, park its old reads in prerot/, log it as pending."""
    before = accepted_now(work).get(p, 0)
    subprocess.run([sys.executable, "-I", str(HERE / "imgtool.py"), "rotate", str(deg), str(work / "jpeg" / f"{p}.jpg")], check=True, capture_output=True)
    for run in RUNS + OLD_READS:
        f = work / run / f"{p}.json"
        if f.exists():
            (work / "prerot" / run).mkdir(parents=True, exist_ok=True)
            f.replace(work / "prerot" / run / f"{p}.json")
    log.write(f"{p} {deg} pending {before}\n")


def settle(work):
    rot_file = work / "rotations.txt"
    if not rot_file.exists():
        print("settle: nothing to settle"); return
    now = accepted_now(work)
    lines, reverted = [], 0
    for line in rot_file.read_text().splitlines():
        f = line.split()
        if len(f) >= 4 and f[2] == "pending":
            p, deg, before = f[0], int(f[1]), int(f[3])
            after = now.get(p, 0)
            if after < before:
                subprocess.run([sys.executable, "-I", str(HERE / "imgtool.py"), "rotate", str(360 - deg), str(work / "jpeg" / f"{p}.jpg")], check=True, capture_output=True)
                for run in RUNS + OLD_READS:
                    old = work / "prerot" / run / f"{p}.json"
                    if old.exists():
                        old.replace(work / run / f"{p}.json")
                    else:
                        (work / run / f"{p}.json").unlink(missing_ok=True)
                line = f"{p} {deg} reverted {before} {after}"; reverted += 1
            else:
                line = f"{p} {deg} kept {before} {after}"
            print(f"  {line}")
        lines.append(line)
    rot_file.write_text("\n".join(lines) + "\n")
    print(f"settle: {reverted} reverted")


def main():
    if sys.argv[1] == "--settle":
        return settle(Path(sys.argv[2]))
    work = Path(sys.argv[1])
    m = Matcher(work)
    rot_file = work / "rotations.txt"
    done = {l.split()[0] for l in rot_file.read_text().splitlines() if l.strip()} if rot_file.exists() else set()
    rows = photo_rows(work)
    cands = []
    for r in rows:
        p = r["photo"]
        if p in done:
            continue  # already rotated once; don't spin it again
        reads = [load_json(work / run / f"{p}.json") for run in RUNS if (work / run / f"{p}.json").exists()]
        seen = max((sum(1 for s in d.get("slots", []) if s.get("status") not in ("empty", "back", "missing")) for d in reads), default=0)
        if seen and int(r["accepted"]) / seen < POOR:
            base = matched(m, load_json(work / "medium" / f"{p}.json")) if (work / "medium" / f"{p}.json").exists() else 0
            cands.append((p, base))
    if not cands:
        print("reorient: 0 photos rotated (no poor pages to test)")
        return

    tmp = Path(tempfile.mkdtemp(prefix="reorient-", dir=work))
    try:
        for deg, name in ((90, "cw"), (270, "ccw")):
            (tmp / name).mkdir()
            for p, _ in cands:
                dst = tmp / name / f"{p}.jpg"
                shutil.copy(work / "jpeg" / f"{p}.jpg", dst)
                subprocess.run([sys.executable, "-I", str(HERE / "imgtool.py"), "rotate", str(deg), str(dst)], check=True, capture_output=True)
            effort = (os.environ.get("OCR_EFFORTS") or "low,medium,xhigh").split(",")[1].strip()
            subprocess.run([sys.executable, "-I", str(HERE / "ocr.py"), str(tmp / name), str(tmp / f"{name}-out"),
                            "--effort", effort], check=False)
        rotated = 0
        with open(rot_file, "a") as log:
            for p, base in cands:
                best_deg, best = 0, base
                for deg, name in ((90, "cw"), (270, "ccw")):
                    f = tmp / f"{name}-out" / f"{p}.json"
                    if f.exists():
                        n = matched(m, load_json(f))
                        if n >= best + MARGIN:
                            best_deg, best = deg, n
                print(f"  {p}: as shot {base}, best {best} at {best_deg}°")
                if best_deg:
                    rotate(work, p, best_deg, log)
                    rotated += 1
                else:
                    log.write(f"{p} 0 unchanged {base}\n")  # tested; don't test again
        print(f"reorient: {rotated} photos rotated")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
