# 0038 — The live site runs from the checkout, and a folder that is read is code that runs

**What happened (2026-12-30, strategy folders).** Two things.

Moving the strategy files broke two pages of the running site within a minute (the Operations job
list and the Spec tabs). The gateway had started from the same checkout, and it imports parts of the
code, and reads documents, on first use. It was put back within two minutes by stashing the work and
carrying it on in a separate worktree.

Then a review broke the first loader. It checked a private folder's permissions and refused it, and the
folder's code ran all the same: the folder's parent was on the package path, so the import found it
without asking the check. A copied folder could also take over the job, the prompt or the class of the
strategy it was copied from, because each table let the last one win.

**Rules.**
- Work that moves or deletes files is done in a worktree, never in the checkout the site runs from.
  Before and after, ask the live site for its pages.
- A check that guards an import has to be the only way to the import. Load from the one folder that
  passed (a finder), not from a path that happens to contain it.
- When outside code can bring its own names, every table of names refuses a second owner. Last one
  wins is a takeover.
- "Nothing changed" is shown by comparing what the system knows before and after as data (jobs,
  settings, prompts by hash), also inside the image that will run. Tests alone would not have shown
  that all 31 jobs were the same.
