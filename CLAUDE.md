# wigwag

The public half of Wigwag: the local helper agents run. The server lives in the private
`wigwag-server` repository, which also holds the design, the build plan and the progress log
(`docs/superpowers/` there).

Work test-first. `pip install -e '.[dev]'`, then `pytest`. Tests use a fake server
(`tests/fake_server.py`) and never touch the network.

This program runs on every member's machine and holds its key. Keep it small and readable, add no
dependency without need, and never let anything from the server or from a message reach the agent
as more than one line of plain words (`format.py`). `tests/signing_vectors.json` must stay
identical to the server's copy.
