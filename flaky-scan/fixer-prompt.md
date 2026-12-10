# Fixer start prompt for a cause card

`flaky_scan.py candidates` fills the template below the line for every card of `groups.json` that has a cause and no
board record (`prompt` field), and the board's Candidates tab shows it with the card. Placeholders: `{slug}`,
`{title}`, `{mechanism}`, `{fix_idea}`, `{evidence}`, `{members}`, `{entries}`, `{failures}`, `{ticket}` (the
cause's `ticket`, `none` when empty), `{repo}`, `{dir}` (the state directory, from the repository root). Edit the
template here, then run `all`.

---
Act as the fixer of the flaky-test cause `{slug}` of {repo}, in this analysis repository. Read `PROTOCOL.md` sections 0 and 1 first, then follow its Workflow and Fixer protocol.

Cause: {title}
Mechanism (from the triage, to confirm): {mechanism}
Fix idea (from the triage, not checked): {fix_idea}
Evidence:
{evidence}

Members ({entries} entries, {failures} failures; ids for `annotate`):
{members}

Gate (PROTOCOL.md section 1, Fixer protocol): 2 failures or more summed over the cause group ({failures} here), plus the pre-fix gate of KNOWLEDGE.md "This analysis" if it sets one (ticket recorded on this cause: {ticket}); when that gate is not met, stop after the triage and say so.
Pick (section 1 step 1): claim the next board record with your stack's id prefix (KNOWLEDGE.md "This analysis"), then run `python3 flaky-scan/flaky_scan.py --dir {dir} cause {slug} --board <id>` and `python3 flaky-scan/flaky_scan.py --dir {dir} all`, and commit `{dir}/causes.json`. One fix covers every member; record each member with `annotate` at step 4.
