# Review page for a flaky-test fix

A private page that presents the test, its flakiness and the resolution, so the user can review a fix before opening
the PR (user rule, 2026-12-07). This file belongs to the method (`METHOD-PATHS`). The format follows two pages made
by hand in 2026-12; change it when a review shows a section is missing or unused.

## When and where
- **Only when the reviewer answered `GREEN`** (`PROTOCOL.md` section 1, Fixer protocol step 6; the board stage
  becomes `green` in the write that sets `review_url`). Not for `investigating`, `fix-proposed`, `rework`, `on-hold`
  or rejected candidates. A fix that goes back to `rework` and returns to `green` republishes the same page.
- One page per board record, published by the fixer as a **private artifact** (the session's artifact tools,
  `PROTOCOL.md` section 0 **Board tools**: `publish_version`, or the `Artifact` tool). Title:
  `<board id> <TestClass>::<testMethod>`. Tab icon: always `beaker` ("Icon" below).
- Its URL goes in the board record's `review_url` and, when the analysis has a PR footer (`KNOWLEDGE.md` key **PR text**),
  in the footer of the PR body in `draft_link`; nowhere else: never in a repository, a commit or a handover.
- The page is first for the user's review, then for the readers of the PR that links it: the user shares it publicly
  before opening the PR (a session cannot change the sharing). So write nothing on it that must stay private.
- Everything on the page comes from the fixer's verified material (job logs, the diff, the repro and mutation
  results). A claim that was not checked is shown as not checked.

## Content, in this order
1. **Verdict.** Three sentences at the top: what the test guards (the board record's `intent`), what made it
   unstable, what the fix changes. Then 3-4 key figures: failures / runs in the window, branches or jobs hit, repro
   before → after, mutation check result.
2. **The code, in the order it runs.** Trimmed excerpts with `path:lines` at the failing SHA: the test, the product
   code it exercises, the fixture or data provider that carries the timing or the data. Highlight the lines that
   carry the mechanism; one sentence above each excerpt says why it matters.
3. **What the test checks.** Numbered steps of the test; the steps inside the asserted or measured window are
   highlighted; a "Guards" line states the intent. Several related tests: one column each. A sequence diagram when
   two actors and time are involved (client and server, job and queue, test and clock).
4. **The flakiness.** Every CI occurrence used as evidence: date, branch, job link, the failing value. When the value
   is numeric (a duration, a count, a time of day), a true-scale chart against the bound. When the flake and the real
   bug the test exists for show the same symptom, put them side by side.
5. **Evidence ledger.** One row per claim the diagnosis relies on: the claim, its source, the data, and a tag
   (`holds` / `weak` / `refuted` / `not checked`). Include the mechanism's fingerprint in the failing logs
   (`PATTERNS.md` section 2, "A repro shows sensitivity, not the cause") and the hypotheses that were ruled out.
6. **The resolution.** The diff. A small table of the candidate fixes considered, with a column "still catches the
   real bug?" (where a fix that only silences the failure shows); someone else's draft, when the record has an `other_pr_url`,
   is one of them, with why ours differs. The mutation check (what was broken in the product
   code, and that the fixed test fails). The injected repro before and after. What is no longer checked, or
   "nothing". **Windows-load fallback** (`PROTOCOL.md` section 1): the real fix of commit 1 as above, its cost (time
   added, extra steps), the decision to move the tests to `transient-on-windows` and who made it, then commit 2's
   diff; the candidate-fixes table lists both, and the page says that dropping commit 2 keeps the real fix.
7. **Sources.** Run and job ids, SHAs, PR numbers, and the repro in the analysis repository, with two links: "Repro
   notes: `repro/<slug>/` in `<owner>/<repo>`." / "Notes de reproduction : `repro/<slug>/` dans `<owner>/<repo>`." The
   path links to the folder on `main`, the name to the repository (private repository: the path alone, as text). No
   session ids.

## Form
- **Language and theme controls** (user rule, 2026-12-24): at the top right of the header, EN and FR both visible with
  the current one filled, then light/dark behind a sun or moon icon. Both choices are remembered; the defaults are the
  browser language and the viewer's theme. Paste the block of "Language and theme controls" below unchanged. Code,
  identifiers and log excerpts stay as they are.
- **Read on a phone first:** one column, code blocks scroll horizontally, diagrams and charts drawn in SVG or HTML
  that fits the width (no ASCII art). Light and dark themes.
- Check the page once at 390 px width (screenshot) before giving the link; fix overlaps.
- Self-contained (no external data); the design guidance of the artifact tool applies.

## Icon
The same on every page (user rule, 2026-12-24):
- **Tab:** pass `icon: "beaker"` on every publish, whatever the test is about. claude.ai draws it from its own set, picks the
  tint, and ignores an icon the page declares.
- **Header:** the drawing of the Candidates site, linked to the analysis repository: the `<g>` element of
  `board/pages/icon.svg` copied unchanged into
  ```html
  <a href="https://github.com/<owner>/<repo>/" title="<owner>/<repo>" aria-label="<owner>/<repo>" style="display:inline-block;margin:0 8px 0 0;vertical-align:middle;color:<colour>"><svg viewBox="0 0 32 32" aria-hidden="true" style="display:block;margin:0!important;width:28px;height:28px"><g …></g></svg></a>
  ```
  It goes first inside the element that holds the page's id: beside it, it would push the id to the middle of the row.
  With no id row: right before the `<h1>`, the link with `display:block;width:28px;margin:0`. The size stays in `style`: a
  page's own `svg` rule would stretch it. `<colour>`: a colour of the page's theme that reads on the header in light and
  dark; `var(--ctl)` always does. Private analysis repository: the same without `href` and `title`.

## Language and theme controls
The same block on every page, in the header's first row (after the page's id when that row has one, else before the
`<h1>`). The page only sets, in its own `<style>`:
- `header{--ctl:<the header's text colour>;--ctl-on:<the header's background>}`, from its palette;
- its colours with `light-dark()`, and `:root{color-scheme:light dark}` with the `data-theme` overrides;
- what hides the other language, from `<html lang>`, which the block sets: `html[lang=en] .fr,html[lang=fr] .en{display:none}`.
  A script that depends on the language observes that attribute.

```html
<style>
:root[data-review-mode=light]{color-scheme:light!important}:root[data-review-mode=dark]{color-scheme:dark!important}
.controls{display:flex;gap:8px;flex:none;width:max-content;margin:0 0 0 auto;--size:32px}
.controls>*{height:var(--size);border:1px solid color-mix(in srgb,var(--ctl) 50%,transparent);border-radius:6px;overflow:hidden}
.controls .langs{display:flex}
.controls button{box-sizing:border-box;min-width:var(--size);min-height:0;margin:0;padding:0 10px;display:grid;place-items:center;border-width:0;border-radius:0;background:none;color:var(--ctl);font:500 13px/1 system-ui,sans-serif;cursor:pointer}
.controls #mode{width:var(--size);padding:0;border-width:1px;border-radius:6px}
.controls [aria-pressed=true]{background:var(--ctl);color:var(--ctl-on)}
.controls button:focus-visible{outline:2px solid currentColor;outline-offset:-4px}
.controls svg{display:block;width:16px;height:16px;margin:0;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
@media(pointer:coarse){.controls{--size:44px}}
@media(min-width:700px){.controls{float:right;margin-left:16px}}
</style>
<div class="controls"><div class="langs" role="group" aria-label="Language / Langue"><button type="button" data-set="en" aria-label="English">EN</button><button type="button" data-set="fr" aria-label="Français">FR</button></div><button id="mode" type="button"></button></div>
<script>
{
  const root = document.documentElement, langs = document.querySelectorAll('.controls [data-set]'), mode = document.getElementById('mode');
  const load = (key, allowed) => { try { const v = localStorage.getItem(key); return allowed.includes(v) ? v : null; } catch (e) { return null; } };
  const save = (key, value) => { try { localStorage.setItem(key, value); } catch (e) {} };
  // The reader's choice (data-review-mode) wins over the viewer's theme (data-theme), then the system's.
  const system = matchMedia('(prefers-color-scheme: dark)');
  const isDark = () => (root.dataset.reviewMode || root.dataset.theme || (system.matches ? 'dark' : 'light')) === 'dark';
  const moon = '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/>';
  const sun = '<circle cx="12" cy="12" r="4.5"/><path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"/>';
  const draw = () => {
    const dark = isDark(), fr = root.lang === 'fr';
    langs.forEach((b) => b.setAttribute('aria-pressed', b.dataset.set === root.lang));
    mode.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${dark ? sun : moon}</svg>`;
    mode.title = fr ? (dark ? 'Mode clair' : 'Mode sombre') : (dark ? 'Light mode' : 'Dark mode');
    mode.setAttribute('aria-label', mode.title);
  };
  root.lang = load('lang', ['en', 'fr']) || ((navigator.language || '').startsWith('fr') ? 'fr' : 'en');
  const saved = load('mode', ['light', 'dark']);
  if (saved) root.dataset.reviewMode = saved;
  langs.forEach((b) => { b.onclick = () => { root.lang = b.dataset.set; save('lang', root.lang); }; });
  mode.onclick = () => { root.dataset.reviewMode = isDark() ? 'light' : 'dark'; save('mode', root.dataset.reviewMode); };
  new MutationObserver(draw).observe(root, { attributeFilter: ['lang', 'data-theme', 'data-review-mode'] });
  system.addEventListener('change', draw);
  draw();
}
</script>
```

## Done when
`review_url` is set on the board record with `review_read: "owner"` (the page is private) and `review_title` (the artifact's title), in the same write as the
`green` stage, and the reply to the user gives the page link, with a reminder to share the page publicly before
opening the PR when its footer links it.
