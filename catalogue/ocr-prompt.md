You are transcribing a photo of cards in a card-collector binder. The cards are from the card game Android: Netrunner.

The photo may show a full binder page (up to 3×3 pockets) or only part of a page: pages that aren't full are photographed tightly around just the cards. Pockets covered by a plain YELLOW sleeve are empty on purpose. Ignore them.

The cards in this photo are from these factions: {factions}.
The cards in this photo are from these sets: {sets}.
{note}

List ONLY the card fronts you can actually see in the photo. Do not assume a full grid, and do not add entries for pockets you cannot see. If the photo shows 1 card, return 1 entry.

`layout`: "single" for one page or part of one, or "spread" if two pages are visible side by side.

For each visible card, give `pos` as "r1c1" (row 1, column 1), counting rows top to bottom and columns left to right among the cards visible in the photo. For a spread, prefix the left page with "L-" and the right page with "R-".

Copy the card name exactly as PRINTED on the card. Do not use your own knowledge of the game to fill in or correct names. If a word is unreadable, leave it out and use status "partial". A wrong guess is worse than a blank.

- `title`: the card name, printed in large text at the top of the card. Some cards (ICE) are printed sideways, so read in any orientation. Identity cards have a name plus a subtitle, for example "Jinteki" + "Personal Evolution". Put the name in `title` and the subtitle in `subtitle`. Only fill in the subtitle if you can actually read it.
- `subtitle`: "" unless the card is an identity and you can read its subtitle
- `type_line`: the bold type text, such as "ICE: Barrier", "Program: Icebreaker", "Event", "Agenda", "Asset", "Upgrade", "Operation", "Hardware", "Resource", "Identity". Use "" if it is unreadable.
- `number`: the small collector number near the bottom edge, digits only. Use "" if you are not sure.
- `status`: one of
  - `clear`: you can read the whole title
  - `partial`: you can read only part of the title (give that part)
  - `unreadable`: a card front is visible but you cannot read its title
