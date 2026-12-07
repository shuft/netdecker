"""The server's areas, behind serve.py: what each page asks for and saves. routes.py maps the URLs to them.

common      what they share: database connections, the write lock, batch names, which batch is being read
collection  sets, singles, set checks, assembled decks, and the deck browser's data
ai          the AI reading settings and each batch's hints: the prompt they make, the test read
batches     the photo batches: listing, upload, reading (run-binder.sh as a job), delete, title corrections
review      the Review screen: photos, their grids and turns, and what each pocket holds
"""
