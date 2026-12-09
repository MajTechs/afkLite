# <EPIC-ID> — <Epic title>

> Epic page template (UPGRADES §44/§53). The architect fills this in; the kit never seals it.

## Goal
<one paragraph: the outcome this epic ships, and the feature switch that gates it>

feature_switch: <kFeatureName>

## Slices
<EPIC-ID>.1 — <slice title> — task: .brain/wiki/epics/<EPIC-ID>/<EPIC-ID>.1.task.json
<EPIC-ID>.2 — <slice title> — task: .brain/wiki/epics/<EPIC-ID>/<EPIC-ID>.2.task.json
<!-- last slice carries `final: true` on its BACKLOG row; it triggers the epic-end review -->

## delivered:
<!-- one line per slice as it lands, e.g. "WEB-130.1: loader cache, 3/3 tests" — read by the
     ticket package's Dependencies section -->

## Decisions / ADRs
<links to decisions already made (the kit also injects the decision register automatically)>
