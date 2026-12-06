# Product

## Register

product

## Users

One person: the owner of a private knowledge base of trending GitHub repositories, working alone on their own machine (local server, 127.0.0.1, no accounts, no sharing). They want to keep up with what the open-source world is building without reading the trending page every week, and later remember only fragments ("the one that renders video from HTML"). Mostly English, some Italian. Often keyboard-first at a desktop; sometimes a phone on the same network.

Job to be done: recall. Search names, descriptions, topics and README text, relocate the repository, read its README sections, see how long it trended. Browsing the weekly list for rediscovery is secondary.

## Product Purpose

Every week, fetch GitHub's trending repositories, compare them with what is already saved, add the new ones and refresh the known ones, and present them in a local viewer with a natural-language ask page and a sync-status indicator. Success: a half-remembered repository is found in seconds, its README is one click away, and every answer cites the repository and the README section it came from.

## Brand Personality

Media-first, clean sans. A personal library laid out as repository cards, not a feed: image first, text one glance below, quiet chrome. Three words: calm, clear, exact.

## Anti-references

- Generic SaaS dashboard: blue accent, metric tiles, stat-card rows, template feel.
- Chatbot-AI look: purple gradients, sparkle icons, glowing bubbles (relevant to the Ask page).
- Dev-tool terminal: monospace everywhere, neon on black, hacker aesthetic.
- GitHub clone: green buttons, octicon-heavy chrome, star-count leaderboards.

## Design Principles

1. Content first: the repository's image and its text are both the product; search text stays one glance away.
2. Recall beats browse. Every screen optimizes the path search, locate, read, copy.
3. Earned trust. Show provenance (README section, week, rank) and system state (sync, source health) plainly; never imply certainty the pipeline lacks.
4. Keyboard first, touch capable. Every primary action has a key; nothing depends on hover.
5. Quiet by default. No decoration that does not carry information; motion only to explain a state change.

## Accessibility & Inclusion

WCAG 2.2 AA minimum, keyboard-first operation, screen-reader-correct dialog and tabs, visible focus, 4.5:1 body contrast, `prefers-reduced-motion` and light/dark honoured. No meaning by color alone. Content may be bilingual (English/Italian) and READMEs come in many languages; keep `lang` and text handling accent-safe.
