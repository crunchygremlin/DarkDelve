# DarkDelve Mosan copy

This folder is a copy of main Mosan, version 0.24.0 (server.js), copied 2026-12-20; updated 2026-12-23.

Files: `store.js`, `store_json.js`, `server.js`, `graphify.js`, `nodify.js`.

Database: `MOSAN_ROOT` wins if set. Default is `<DarkDelve repo>/.mosan/mosan.db`.
The default change is only in this copy of `store.js` (`dataRoot()`).

Rule: do not edit code here. To update, copy new files from `~/Code/mosan/mcp/`
over this folder, then re-apply the one `dataRoot()` change if upstream changed it.
The database file and data can change freely. Code text does not change here.

Data rule: this database holds DarkDelve dev-process data (state, notes,
proposals, lessons, plans, docs) and the game content catalog (items, monsters,
dungeon levels, special areas, playtest runs). The game must not load it.
The database starts with project row `darkdelve`; documents are converted into
atomic linked nodes by `../ingest.js`, game content by `../ingest-content.js`
(not from this copied folder). `mosan.db` is tracked in git; WAL/SHM and
`.bak` backups are ignored.
