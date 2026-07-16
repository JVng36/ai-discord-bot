# data/ — runtime state

Files the bot generates while running. Everything here except this README is
gitignored.

- `memory.db` — her long-term memory: SQLite rows of facts about server
  members, learned by the local extractor. **This is personal data about
  real people** — audit it with `!facts @user` in Discord, delete entries
  with `!forget`, or open the file in any SQLite viewer (e.g. the VS Code
  "SQLite Viewer" extension). Deleting the file entirely gives her total
  amnesia; she'll relearn from scratch.
