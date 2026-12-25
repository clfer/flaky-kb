# Fixer start prompt for a cause card

`flaky_scan.py candidates` fills the template below the first line for every card of `groups.json` that has a cause,
no board record and is not a CI environment card (`prompt` field), and the Candidates site shows it with the
card. Placeholders: `{slug}`, `{title}`, `{mechanism}`, `{fix_idea}`, `{evidence}`, `{members}`, `{entries}`,
`{failures}`, `{ticket}` (the cause's `ticket`, `none` when empty), `{repo}`, `{dir}` (the state directory, from the
repository root), `{type_note}` (on a state-leak card, a space and the sentence below the second line; empty on a
flaky card). Edit the template here, then run `all`.

---
Act as the fixer of the flaky-test cause `{slug}` of {repo}, in this analysis repository. Read `PROTOCOL.md` sections 0 and 1 first, then follow its Workflow and Fixer protocol.{type_note}

Cause: {title}
Mechanism (from the triage, to confirm): {mechanism}
Fix idea (from the triage, not checked): {fix_idea}
Evidence:
{evidence}

Members ({entries} entries, {failures} failures; ids for `annotate`):
{members}

Gate (PROTOCOL.md section 1, Fixer protocol): 2 failures or more summed over the cause group ({failures} here), plus the pre-fix gate of KNOWLEDGE.md "This analysis" if it sets one (ticket recorded on this cause: {ticket}); when that gate is not met, stop after the triage and say so.
Pick (section 1 step 1): create the next board record with your stack's id prefix (KNOWLEDGE.md "This analysis"), rename this session `<id> worker - <short description>` (PROTOCOL.md section 0, "Session titles"), then run `python3 flaky-scan/flaky_scan.py --dir {dir} claim {slug} --board <id>`, which commits and pushes the claim; if it answers "already taken", stop and say so. Before any investigation, search for someone else's pull request on these tests (section 1 step 2 and "Someone else's pull request"): an open one that is not a draft stops the work. One fix covers every member; record each member with `annotate` at step 4.
---
This cause is a state leak, and the failing tests only reveal it: fix it at its source (reset the state, or scope it to the test that sets it), list every test the leaked state can reach, and restore any assertion that was weakened to live with it.
