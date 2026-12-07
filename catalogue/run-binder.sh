#!/usr/bin/env bash
# Catalogue one binder: HEIC -> JPEG, three reads of each photo (ocr.py, at the three efforts in OCR_EFFORTS),
# a 2-of-3 vote (validate.py). Then re-read any sideways photos (reorient.py) and vote again. Last, the crop pass:
# each photo's pockets found (pockets.py) and every card read once more on its own, close up (ocr.py with
# ocr-crop-prompt.md, at the second effort), for its printing and to settle pockets the reads didn't agree on; and
# the final vote. OCR_CROPS=off skips the close-ups.
# CLOSEUPS_FOR=<photo>[,<photo>...] (serve.py, after a photo's grid was moved by hand) reads just those photos' cards
# on their own again, then votes: nothing else is read, and only the batch's JPEGs are needed, not its photo folder.
# READ_AGAIN=<photo> (serve.py, after a photo was turned by hand) reads that photo from the start: its three reads,
# then its cards on their own as CLOSEUPS_FOR does.
# Usage: run-binder.sh "Binder 1" [corp|runner]
#   Photos/<binder> and runs/<binder>: wherever paths.py says (NETDECKER_PHOTOS and NETDECKER_RUNS, or the
#   places saved on the Settings page).
#   The side (saved to runs/<binder>/side.txt) restricts title matching to that side's cards, as the factions and
#   sets in runs/<binder>/hints.json do. serve.py passes the settings saved on the page as OCR_* (see ocr.py) and
#   the prompt filled in with the batch's hints as OCR_PROMPT_FILE (runs/<binder>/prompt.txt).
# Re-running skips photos already converted, and photos already read with the same request.
# Don't edit this file while it runs: bash reads scripts as it goes.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NAME=$1
PLACES=$(python3 -I "$HERE/paths.py") || exit 1; eval "$PLACES"  # where the data is: NETDECKER_* (paths.py)
SRC="$NETDECKER_PHOTOS/$NAME"
SLUG=$(printf '%s' "$NAME" | tr 'A-Z ' 'a-z-')  # paths.slug()
WORK="$NETDECKER_RUNS/$SLUG"
ROT="$WORK/rotations.txt"
mkdir -p "$WORK/jpeg"
[ -n "${2:-}" ] && echo "$2" > "$WORK/side.txt"
[ -f "$WORK/side.txt" ] || echo "note: no side given; matching against all cards"

if [ -n "${READ_AGAIN:-}" ]; then
  IFS=, read -r E1 E2 E3 <<< "${OCR_EFFORTS:-low,medium,xhigh}"
  [ -z "${OCR_PROMPT_FILE:-}" ] && [ -s "$WORK/prompt.txt" ] && export OCR_PROMPT_FILE="$WORK/prompt.txt"
  for run in "low $E1" "medium $E2" "xhigh $E3"; do
    python3 -I "$HERE/ocr.py" "$WORK/jpeg" "$WORK/${run%% *}" --effort "${run#* }" --only "$READ_AGAIN" \
      || { echo "reading stopped: the photo couldn't be read. Check that the AI server in Settings, AI configuration, is running."; exit 1; }
  done
  if [ "${OCR_CROPS:-on}" = off ]; then  # no close-ups: the pockets keep the vote
    python3 -I "$HERE/pockets.py" "$WORK" --photo "$READ_AGAIN" || { echo "finding the pockets failed"; exit 1; }
    crops=(); [ -d "$WORK/crop/read" ] && crops=(--crops "$WORK/crop/read")  # the other photos' close-ups still count
    python3 -I "$HERE/validate.py" "$WORK/$SLUG" ${crops[@]+"${crops[@]}"} "$WORK/low" "$WORK/medium" "$WORK/xhigh"
    exit
  fi
  CLOSEUPS_FOR=$READ_AGAIN
  unset OCR_PROMPT_FILE  # the close-ups use their own prompt
fi

if [ -n "${CLOSEUPS_FOR:-}" ]; then
  IFS=, read -r E1 E2 E3 <<< "${OCR_EFFORTS:-low,medium,xhigh}"
  python3 -I "$HERE/pockets.py" "$WORK" --photo "$CLOSEUPS_FOR" --crops || { echo "finding the pockets failed"; exit 1; }
  OCR_PROMPT_FILE="$HERE/ocr-crop-prompt.md" python3 -I "$HERE/ocr.py" "$WORK/crop/jpeg" "$WORK/crop/read" --effort "$E2" \
    --only "$CLOSEUPS_FOR" \
    || { echo "reading stopped: no card could be read. Check that the AI server in Settings, AI configuration, is running."; exit 1; }
  python3 -I "$HERE/validate.py" "$WORK/$SLUG" --crops "$WORK/crop/read" "$WORK/low" "$WORK/medium" "$WORK/xhigh"
  exit
fi

for f in "$SRC"/*.HEIC "$SRC"/*.heic "$SRC"/*.jpg "$SRC"/*.JPG "$SRC"/*.jpeg "$SRC"/*.png; do
  [ -e "$f" ] || continue
  b=$(basename "${f%.*}")
  [ -s "$WORK/jpeg/$b.jpg" ] && continue
  python3 -I "$HERE/imgtool.py" convert "$f" "$WORK/jpeg/$b.jpg"
  # re-apply a rotation found earlier by reorient.py
  deg=$( [ -f "$ROT" ] && awk -v b="$b" '$1==b && $3!="reverted"{print $2}' "$ROT" | tail -1 )
  [ -n "$deg" ] && python3 -I "$HERE/imgtool.py" rotate "$deg" "$WORK/jpeg/$b.jpg"
done

# Drop generated files for photos no longer in the source folder (e.g. replaced by a retake)
for j in "$WORK/jpeg"/*.jpg; do
  [ -e "$j" ] || continue
  b=$(basename "$j" .jpg)
  ls "$SRC/$b".* >/dev/null 2>&1 && continue
  rm -f "$j" "$WORK"/{low,medium,xhigh,yellow}/"$b".{json,bad,err}
  echo "removed results for $b (photo no longer in $NAME)"
done
echo "$(ls "$WORK/jpeg" | wc -l | tr -d ' ') photos in $NAME"

# Reads 1-3 go in folders named for the first efforts used (low, medium, xhigh: paths.READS), whatever they are now.
IFS=, read -r E1 E2 E3 <<< "${OCR_EFFORTS:-low,medium,xhigh}"
[ -z "${OCR_PROMPT_FILE:-}" ] && [ -s "$WORK/prompt.txt" ] && export OCR_PROMPT_FILE="$WORK/prompt.txt"
read_once() {  # folder, effort; stop the batch if nothing could be read (exit 2) or the settings are bad (exit 1)
  python3 -I "$HERE/ocr.py" "$WORK/jpeg" "$WORK/$1" --effort "$2" \
    || { echo "reading stopped: no photo could be read. Check that the AI server in Settings, AI configuration, is running."; exit 1; }
}
read_and_vote() {
  read_once low "$E1"
  read_once medium "$E2"
  read_once xhigh "$E3"
  python3 -I "$HERE/validate.py" "$WORK/$SLUG" "$WORK/low" "$WORK/medium" "$WORK/xhigh"
}

read_and_vote
out=$(python3 -I "$HERE/reorient.py" "$WORK")
echo "$out"
if ! printf '%s' "$out" | grep -q "reorient: 0 photos rotated"; then
  read_and_vote
fi
# keep rotations that improved the 3-read vote, revert the rest (also settles --force rotations)
out=$(python3 -I "$HERE/reorient.py" --settle "$WORK")
echo "$out"

if [ "${OCR_CROPS:-on}" = off ]; then  # the batch-management setting: no close-ups, the pockets keep the vote
  python3 -I "$HERE/pockets.py" "$WORK" || { echo "finding the pockets failed"; exit 1; }
  python3 -I "$HERE/validate.py" "$WORK/$SLUG" "$WORK/low" "$WORK/medium" "$WORK/xhigh"
else
  python3 -I "$HERE/pockets.py" "$WORK" --crops || { echo "finding the pockets failed"; exit 1; }
  OCR_PROMPT_FILE="$HERE/ocr-crop-prompt.md" python3 -I "$HERE/ocr.py" "$WORK/crop/jpeg" "$WORK/crop/read" --effort "$E2" \
    || echo "close-up reads failed: the pockets keep the three reads' vote"
  python3 -I "$HERE/validate.py" "$WORK/$SLUG" --crops "$WORK/crop/read" "$WORK/low" "$WORK/medium" "$WORK/xhigh"
fi
