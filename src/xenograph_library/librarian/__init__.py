"""The librarian commands (docs/librarian.md): add-shelf, move, split, merge, checkout, inventory, withdraw,
merge-ids, edition, reserve, release and wants, and the library checks (check-room, check-library).

Every command works on local checkouts only and never pushes: a step that needs something published stops, says
what to publish, and the next run (`--resume N`) confirms it and goes on.
"""
