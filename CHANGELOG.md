# Changelog

## Unreleased

Your binder photos are now your collection. Sets and cards that aren't in a binder are manually added on top.

- **Counted from your photos:** each pocket counts as many copies as it holds. Set the cards per pocket for a whole
  batch (1 to 4), or for one pocket on the Review screen.
- **Sets discovered from your photos:** My collection, Sets lists the sets found in your binders under Automatically
  discovered, each with the cards it's missing. Sets that aren't in a binder go under Manually added, and their cards
  count on top of your photos. Set symbols come from NetrunnerDB.
- **Cards:** My collection, Cards has three tabs: All, Missing and Manually added. Add a missing card from Missing or
  from a set's list, to the set of your choice.
- **Unchecked cards:** cards the AI wasn't sure of aren't counted until you check them. Each batch and the page
  headers say how many are left.
- **Constructed decks:** Construct a deck and its cards keep counting while they're out of your binders, never twice,
  and never more than you had free. When two constructed decks need the same cards, the one constructed first gets
  them. Deconstruct frees them for other decks. The Constructed tab shows each deck as a stack of its cards.
- **Pull list:** a deck's Pull list says which binder and page to take each card from, then what's not in your
  binders, then what's missing or in another constructed deck. A deck constructed later never sends you to pockets an
  earlier one emptied.
- **Deck descriptions:** shown with their formatting, game symbols included.
- **Binders:** the tab for importing photos is now Binders, with New import and Imported.
- **Switches and chips:** on/off settings are switches, and the Decks faction filters are chips. The Decks sidebar has
  the same gap above every filter.
- **Plainer wording:** photos are processed and their cards recognised. A pocket worth a second look is marked
  "Counted - needs verification", with the reason in the To check list.

### Upgrading

The database is upgraded when Netdecker starts. Before the change to counting from photos, it saves a copy as
`collection/backups/netdecker-before-switch.db`.

- **Sets you ticked before:** they no longer count, because your photos now do. My collection lists them, with the
  copies they counted, so you can add back any that aren't in a binder.
- **Decks you built before:** they become constructed decks. Their copies and Pull list are worked out the first time
  they're used.
- **Pre-built decks:** a deck that came built in its box isn't in your binders, so add its set manually.
