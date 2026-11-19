# ADR-0007 — Local web UI on the Python standard library

- Status: Accepted; the rule on packages amended by ADR-0024
- Date: 2026-11-04
- Deciders: Harald Lapp (owner)

## Context

Reviewing thousands of files needs previews, version comparison and fast decisions, which a CLI does
poorly. The UI displays hostile-by-assumption content from old archives and writes to the catalog. A local
web server is also reachable by any website open in the same browser, through forged requests and DNS
rebinding. The tool should stay easy to install for other people.

## Decision

- Use Python only, with SQLite and no third-party packages. The server is `http.server`, with HTML
  rendered on the server and a small script for shortcuts.
- Bind to 127.0.0.1 only, with no option to change it.
- Reject requests with an unexpected `Host` header, and reject writes that are not same-origin, using
  `Sec-Fetch-Site` with `Origin` as fallback.
- Send a strict Content Security Policy without inline scripts or styles, plus `nosniff`.
- Escape everything from the archive. Serve raw bytes only for allow-listed image types, recognised by
  content.
- Use English for the interface.

## Consequences

Positive:

- Nothing to install beyond Python, and a small attack surface.
- Works offline, and archive content cannot run scripts in the browser.
- Keyboard-driven review stays fast.

Negative / costs:

- HTML built in Python is harder to maintain than templates, and `review.py` already needs splitting.
- No authentication: anyone with a local account on the machine can reach it.
- Security depends on browsers sending the expected headers. A real bug arose here: `no-referrer` made
  browsers send `Origin: null`, which blocked all saving while synthetic tests passed. Real-browser
  testing is therefore mandatory.

## Alternatives considered

- **Flask or FastAPI with templates.** More comfortable, but adds dependencies for little gain at this size.
- **A desktop GUI toolkit.** Heavier to install and less portable, and harder to give rich previews.
- **A terminal UI.** Light, but cannot show images or ANSI art well.

## Related

- ADR-0004 (what the UI writes)
