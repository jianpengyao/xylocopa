# Helping out

If you find a bug, [tell me about it](https://github.com/jianpengyao/xylocopa/issues/new/choose). Small fixes can go straight into a pull request. For anything bigger, open an issue first, so you don't build something that won't fit.

You need a Mac or a Linux computer. Fork the repository, clone the branch `main`, and run `./setup.sh`. After a change, `./tidier restart` builds the app again and restarts it.

If you use the app yourself, take a second folder for this. Only one copy can run at a time, and each has its own tasks and settings, so the new one starts empty and yours wait in `~/tidier`. Stop your agents before you switch. To get back to yours, run `./tidier start` in `~/tidier`.

Before you send your change, run the tests.

```bash
cd frontend && npx vitest run

cd ../orchestrator
../.venv/bin/pip install pytest pytest-asyncio   # only the first time
../.venv/bin/python -m pytest tests
```

Then try it on a phone, or in a narrow browser window. If people can see the change, add a screenshot, with nothing private in it.

A few habits of this code:

- Read [the map of the code](docs/ARCHITECTURE.md) first, above all the part about what must not break.
- Look at the real state, in the database, tmux or the chat's own file. Don't guess it from how long something took.
- React to events. Don't scan everything every few seconds.
- Commit messages look like this: `[frontend] fix image zoom`.
- Run `tools/install-git-hooks.sh` once. It stops a push with your keys in it, and builds the app again after a commit.

What you send is under the [Apache 2.0 license](LICENSE), like the rest. Be kind to each other. [More on that](CODE_OF_CONDUCT.md).
