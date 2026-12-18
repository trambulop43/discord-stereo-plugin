# Branching and merge workflow

`main` always holds reviewed, working code. Nobody pushes to it directly.

## Rules
1. **Branch from `main`**, one branch per piece of work. Names are `<type>/<topic>`:
   `agent/core`, `agent/licensing`, `feature/<topic>`, `fix/<topic>`, `docs/<topic>`.
2. **Small, focused commits** with a message that says what and why.
3. **Push only your own branch.** No force-push, no pushing to someone else's branch.
4. **Merge through a pull request** into `main`. The repo owner reviews and merges.
5. **Integrate before main.** Agent branches are first combined on `integration/<round>`,
   where conflicts are resolved and the full test suite is run. That one branch gets the PR.
6. **Delete a branch after it merges.**
7. **Never commit secrets.** `dev-private/` (key generator, signing key) is gitignored and
   stays off GitHub. If a secret is committed by mistake, rotate it; deleting the commit is not enough.

## Round 1 branches
| Branch | Content |
|---|---|
| `agent/core` | discovery, patch engine, backup/restore, CLI |
| `agent/recon-stereo-hpf` | stereo + high-pass signatures and recon notes |
| `agent/recon-bitrate-gain` | bitrate + gain signatures and recon notes |
| `agent/licensing` | client license verifier (public key only) |
| `agent/gui` | desktop GUI |
| `agent/packaging` | PyInstaller build, silent install, re-patch task |
| `integration/round-1` | all of the above merged and tested; PR target for `main` |
